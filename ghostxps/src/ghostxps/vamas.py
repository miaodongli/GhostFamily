"""ISO 14976 VAMAS transfer files, complete one-dimensional XPS blocks.

Each field is a line, including empty fields. Block ordinal and signal channel
identify a scan, even if the instrument reuses every human-readable label.
"""

from __future__ import annotations

from math import isfinite
from pathlib import Path

import numpy as np

from .model import Spectrum, XPSError

_MAGIC = "VAMAS Surface Chemical Analysis Standard Data Transfer Format 1988 May 4"
_AXIS = {
    "bindingenergy": "BE",
    "binding": "BE",
    "be": "BE",
    "kineticenergy": "KE",
    "kinetic": "KE",
    "ke": "KE",
}
_UNITS = {
    "c/s": "cps",
    "cts/s": "cps",
    "counts/s": "cps",
    "count/s": "cps",
    "countspers": "cps",
    "countspersecond": "cps",
    "cps": "cps",
    "count": "counts",
    "counts": "counts",
    "cts": "counts",
    "a.u.": "a.u.",
    "au": "a.u.",
    "arb.units": "a.u.",
}


def _key(value: str) -> str:
    return "".join(value.casefold().split())


class _Fields:
    def __init__(self, data: bytes):
        if not data.removeprefix(b"\xef\xbb\xbf").startswith(_MAGIC.encode()):
            raise XPSError("format", "缺少 VAMAS 文件标志，不能按普通文本导入")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        # splitlines would treat 0x85 in legacy single-byte comments as a newline.
        self.lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self.pos = 0
        self.block = 0

    def fail(self, reason: str, code: str = "invalid_vamas"):
        scope = f"第 {self.block} 块" if self.block else "文件头"
        raise XPSError(code, f"VAMAS {scope}第 {max(self.pos, 1)} 行，{reason}")

    def pop(self) -> str:
        if self.pos >= len(self.lines):
            self.fail("意外截断")
        self.pos += 1
        return self.lines[self.pos - 1].strip().rstrip("\x00").strip()

    def take(self, n: int):
        if n < 0 or n > len(self.lines) - self.pos:
            self.fail("字段数与文件长度矛盾")
        return [self.pop() for _ in range(n)]

    def integer(self, minimum: int = 0) -> int:
        try:
            value = int(self.pop())
        except ValueError:
            self.fail("预期整数")
        if value < minimum:
            self.fail("计数超出允许范围")
        return value

    def number(self, optional: bool = False) -> float | None:
        try:
            value = float(self.pop())
        except ValueError:
            self.fail("预期数值")
        if not isfinite(value):
            self.fail("数值非有限")
        if abs(value) >= 1e36:  # VAMAS missing-value sentinel (1e37)
            if optional:
                return None
            self.fail("必需的数值缺失")
        return value


def _unit(label: str, units: str) -> str | None:
    # CasaXPS writes d for an unspecified/dimensionless unit. Only infer
    # counts from an explicit Counts label, never from dwell time or magnitude.
    key = _key(units)
    if key in {"d", "dimensionless", "1"}:
        return _UNITS.get(_key(label), "a.u.")
    if key in {"", "none"}:
        return _UNITS.get(_key(label))
    return _UNITS.get(key)


def _block(r, *, mode, scan, variables, additions, instrument):
    block_name, sample = r.take(2)
    timestamp = r.take(7)  # acquisition timestamp, including UTC offset
    comments = r.take(r.integer())
    technology = r.pop().upper()
    if technology != "XPS":
        r.fail("含非 XPS 测量，拒绝混合技术文件", "unsupported_technique")
    position = r.take(2) if mode == "MAP" else None
    variables_now = r.take(len(variables))
    source = r.pop()
    photon = r.number(optional=True)
    if photon is not None and photon <= 0:
        r.fail("无效的光子能量")
    r.take(3)  # source power and spot size
    if mode == "MAP":
        r.take(2)  # field of view
    r.take(2)  # incident angles
    analyzer = r.pop()
    resolution = r.number(optional=True)
    r.take(1)
    work_function, bias = r.number(True), r.number(True)
    r.take(4)  # analysis area, analyzer angles
    species, transition = r.take(2)
    charge = r.number(optional=True)
    if scan == "REGULAR":
        axis_label, axis_unit = r.take(2)
        start, step = r.number(), r.number()
        if step == 0:
            r.fail("能量步长为零")
        columns = r.integer(1)
        offset = 0
    else:
        columns = r.integer(2)
        axis_label, axis_unit = r.take(2)
        offset = 1

    energy = _AXIS.get(_key(axis_label))
    if not energy or _key(axis_unit) != "ev":
        r.fail("能量轴须明确标明结合能或动能且使用 eV", "units")
    labels = r.take(2 * (columns - offset))
    channels = list(zip(labels[::2], labels[1::2]))
    signal_mode = r.pop()
    dwell, sweeps = r.number(optional=True), r.number(optional=True)
    r.take(4)  # signal time correction and orientation
    r.take(3 * r.integer() + additions)
    count = r.integer(1)
    if count % columns or count // columns < 2:
        r.fail("采样点数与信号列数矛盾")
    # Each declared column has extrema, including the explicit axis if irregular.
    for _ in range(2 * columns):
        r.number(optional=True)
    if count > len(r.lines) - r.pos:
        r.fail("采样值截断")
    values = np.fromiter((r.number() for _ in range(count)), dtype=float, count=count)
    values = values.reshape(-1, columns)
    x = start + step * np.arange(len(values), dtype=float) if scan == "REGULAR" else values[:, 0]
    label = " ".join(s for s in (species, transition) if _key(s) not in {"", "none"})
    label = label or block_name or f"XPS {r.block}"
    info = {
        "format": "VAMAS",
        "block": r.block,
        "sample": sample,
        "block_name": block_name,
        "instrument": instrument,
        "scan": scan,
        "mode": mode,
        "position": position,
        "photon_ev": photon,
        "source": source,
        "analyzer": analyzer,
        "pass_energy_ev": resolution if analyzer.upper() == "FAT" else None,
        "work_function_ev": work_function,
        "bias_v": bias,
        "charge": charge,
        "variables": [[*v, value] for v, value in zip(variables, variables_now)],
        "signal_mode": signal_mode,
        "dwell_s": dwell,
        "scans": sweeps,
        "channels": channels,
        "calibration_note": any(line.lower().startswith("calib ") for line in comments),
    }
    spectra = []
    for channel, (name, units) in enumerate(channels):
        # Transmission and auxiliary curves are not count signals.
        if _key(name).startswith(("transmission", "background", "residual", "fit", "envelope")):
            continue
        unit = _unit(name, units)
        if unit is None:
            r.fail("无法确认强度单位", "units")
        meta = dict(
            info,
            timestamp=timestamp,
            channel=channel + 1,
            signal=name,
            signal_unit=units,
        )
        spectra.append(
            Spectrum(
                x=x,
                y=values[:, offset + channel],
                label=label,
                energy=energy,
                unit=unit,
                meta=meta,
            )
        )
    if not spectra:
        r.fail("该块没有独立的 XPS 强度信号")
    return spectra


def read_vamas(path: Path) -> list[Spectrum]:
    """Read VMS/NPL as acquired. Keep direction and units, without applying
    calibration comments, reversing KE axes, or merging mapped positions.
    """
    r = _Fields(Path(path).read_bytes())
    if r.pop() != _MAGIC:
        r.fail("不是支持的 VAMAS 文件", "format")
    _, instrument, _, _ = r.take(4)
    r.take(r.integer())
    mode, scan = r.pop().upper(), r.pop().upper()
    if mode not in {"NORM", "MAP"} or scan not in {"REGULAR", "IRREGULAR"}:
        r.fail("仅支持 NORM 或 MAP 独立点位的一维规则与非规则扫描", "unsupported_mode")
    r.integer()  # number of spectral regions
    if mode == "MAP":
        for _ in range(3):
            r.integer(1)
    fields = r.take(2 * r.integer())
    variables = list(zip(fields[::2], fields[1::2]))
    if r.pop() not in ("0", "+0"):
        r.fail("不支持字段继承或省略的压缩块", "unsupported_mode")
    r.take(r.integer())  # manual field indices
    extras, additions = r.integer(), r.integer()
    r.take(extras)
    n_blocks = r.integer(1)
    spectra = []
    for index in range(1, n_blocks + 1):
        r.block = index
        spectra.extend(
            _block(
                r,
                mode=mode,
                scan=scan,
                variables=variables,
                additions=additions,
                instrument=instrument,
            )
        )
    if _key(r.pop()) != "endofexperiment" or any(x.strip() for x in r.lines[r.pos :]):
        r.fail("结束标识缺失或块数不符")
    return spectra
