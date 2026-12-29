"""Read Avantage VGD 2.1 scans and VGP v1 Data Spaces. Never follow embedded absolute paths."""

from __future__ import annotations

import math
import re
from pathlib import Path, PureWindowsPath
import stat
from struct import error as StructError
from struct import unpack_from
from uuid import UUID

import numpy as np
import olefile

from .model import Spectrum, XPSError

_DATASPACE = "1F17DDF5-6187-11D1-8AD7-006097D69B02"
_STANDARD = "\x05Q5nw4m3lIjudbfwyAayojlptCa"
_ITEM = b"\xff\xff\x01\x00\x0e\x00CDataSpaceItem"
_MAX_POINTS = 2_000_000
_BAD_OLE = (OSError, ValueError, IndexError, KeyError, OverflowError, StructError, TypeError)


def _require(condition, code="vgd_structure", msg="VGD 结构不完整或版本不受支持"):
    if not condition:
        raise XPSError(code, msg)


def _stream(doc, name: str, limit: int = 2**20) -> bytes:
    n = doc.get_size(name)
    _require(0 < n <= limit, "avantage_stream", "Avantage 数据流长度异常")
    data = doc.openstream(name).read()
    _require(len(data) == n, "avantage_stream", "Avantage 数据流截断")
    return data


def _properties(buf: bytes) -> dict:
    """Read only known STDPROPSET fields. olefile.getproperties loses VT_R4 here."""
    _require(buf[:2] == b"\xfe\xff" and unpack_from("<I", buf, 24)[0] == 1)
    (start,) = unpack_from("<I", buf, 44)
    length, n = unpack_from("<II", buf, start)
    _require(start >= 48 and length <= len(buf) - start and 0 < n <= 8192)
    fields = {}
    for i in range(n):
        pid, relative = unpack_from("<II", buf, start + 8 + 8 * i)
        _require(relative >= 8 + 8 * n and relative <= length - 4 and pid not in fields)
        fields[pid] = relative
    positions = sorted(fields.values())
    _require(len(set(positions)) == n)
    ends = dict(zip(positions, positions[1:] + [length]))
    p = {}
    for pid in (3, 4, 9, 12, 13, 15, 103, 105, 305, 306, 307, 310, 311, 312, 316, 404, 406, 1060):
        if pid not in fields:
            continue
        pos = fields[pid]
        (vt,) = unpack_from("<I", buf, start + pos)
        value = buf[start + pos + 4 : start + ends[pos]]
        if pid == 3:  # VT_CLSID, also used in VGP Data Spaces
            _require(vt == 72)
            p[pid] = str(UUID(bytes_le=value[:16]))
        elif pid in (13, 15):
            _require(vt == 31)
            (count,) = unpack_from("<I", value)
            _require(2 * count + 4 <= len(value))
            p[pid] = value[4 : 4 + count * 2].decode("utf-16le").rstrip("\0")
        else:
            _require(vt in (2, 3, 4, 5))
            (number,) = unpack_from({2: "<h", 3: "<i", 4: "<f", 5: "<d"}[vt], value)
            _require(math.isfinite(number))
            if vt == 4:
                # The Excel report uses decimal settings, while the instrument
                # stores these parameters in single precision (not the axis).
                p[f"stored_{pid}"] = number
                number = float(str(np.float32(number)))
            p[pid] = number
    return p


def _axis(doc) -> tuple[int, float, float]:
    buf = _stream(doc, "VGSpaceAxes")
    version, dimensions = unpack_from("<II", buf)
    _require(version == 0x20000)
    _require(dimensions == 1, "vgd_dimensions", "仅支持一维谱，不展开深度、角度或成像数据")
    pos = 8
    labels = []
    for _ in range(3):
        (size,) = unpack_from("<I", buf, pos)
        pos += 4
        _require(size % 2 == 0 and pos + size <= len(buf))
        labels.append(buf[pos : pos + size].decode("utf-16le").rstrip("\0"))
        pos += size
    _require(pos + 25 == len(buf))
    n, origin, step, regular, kind = unpack_from("<IddBI", buf, pos)
    _require(
        kind == 1 and regular == 1 and labels[2].lower() in ("", "ev"),
        "vgd_axis",
        "只支持等间距的 eV 能量谱",
    )
    _require(2 <= n <= _MAX_POINTS and math.isfinite(origin) and math.isfinite(step) and step != 0)
    axes = _stream(doc, "VGDataAxes")
    _require(
        len(axes) == 24 and unpack_from("<6I", axes) == (version, 1, 0, n - 1, 1, 0),
        "vgd_dimensions",
        "采集轴与数据轴不一致或包含多个通道",
    )
    _require(doc.get_size("VGData") == 8 * n, "vgd_count", "VGD 点数与信号长度不符")
    return n, origin, step


def _scan(doc, label: str) -> Spectrum:
    _require(doc.root.clsid == _DATASPACE and _stream(doc, "VersionInfo") == b"\x01\x00\x02\x00")
    n, origin, step = _axis(doc)
    p = _properties(_stream(doc, _STANDARD))
    # New files can omit DS_GEPROPID_TECHNIQUE. Only an explicit X-ray
    # source type (DS_SOPROPID_STYPE), not a filename, can then identify XPS.
    source = p.get(103)
    _require(
        p.get(4) in (1, None)
        and (source is None or source in range(1, 18))
        and (p.get(4) == 1 or source is not None),
        "vgd_technique",
        "测量技术不是 XPS 或缺少可确认的 XPS 技术与光源信息",
    )
    _require(
        p.get(12, 11) == 11
        and p.get(13, "Counts").lower() == "counts"
        and p.get(15, "").lower() in ("", "counts"),
        "vgd_intensity",
        "VGD 信号不是已验证的计数通道",
    )
    _require(
        p.get(316) in (0, 1, None) and p.get(1060) in (0, 1, 2, None),
        "vgd_scale",
        "未知束缚能/动能标识",
    )
    _require(
        not p.get(307) and not p.get(310),
        "vgd_correction",
        "包含尚未验证的仪器校正或偏移，不自动叠加",
    )
    photon = p.get(105)
    _require(photon is None or photon > 0, "vgd_source", "光源能量无效")
    kinetic = origin + step * np.arange(n)
    display_be = p.get(1060) == 2 or (p.get(1060) != 1 and p.get(316) == 1)
    use_be = display_be and photon is not None
    meta = {
        "format": "VGD",
        "vgd_version": "2.1",
        "vgd_id": p.get(3),
        "technique_basis": "XPS" if p.get(4) == 1 else "xray_source",
        "source_type": source,
        "photon_ev": photon,
        "pass_energy_ev": p.get(404),
        "photon_ev_stored": p.get("stored_105", photon),
        "dwell_s": p.get(305),
        "dwell_s_stored": p.get("stored_305", p.get(305)),
        "scans": p.get(306),
        "acquisition_mode": p.get(311),
        "direction": p.get(312),
        "generated_by": p.get(9),
        "acquisition_scale": p.get(316),
        "instrument_correction": p.get(307),
        "instrument_offset": p.get(310),
        "axis_conversion": "BE=photon_eV-KE" if use_be else "native_KE",
        "native_ke_step_ev": step,
    }
    if display_be and photon is None:
        meta["warning"] = "光源能量缺失，保留动能轴，不能转换为结合能"
    # Preserve VGData counts and channel order. Counts/s from a GUI or
    # report can depend on dwell, detector mode, scans and display settings.
    return Spectrum(
        x=photon - kinetic if use_be else kinetic,
        y=np.frombuffer(_stream(doc, "VGData", 8 * n), dtype="<f8"),
        label=label,
        energy="BE" if use_be else "KE",
        unit="counts",
        meta=meta,
    )


def read_vgd(path: Path) -> list[Spectrum]:
    """Read a single, validated one-dimensional XPS DataSpace."""
    path = Path(path)
    try:
        with olefile.OleFileIO(path, raise_defects=olefile.DEFECT_INCORRECT) as doc:
            return [_scan(doc, path.stem)]
    except XPSError:
        raise
    except _BAD_OLE:
        raise XPSError("vgd_structure", "无法读取 VGD 复合文档或必要的数据流") from None


def _mfc_string(data: bytes, pos: int) -> tuple[str, int]:
    # MFC CString records use a length in characters and a Unicode marker.
    wide = data[pos : pos + 3] == b"\xff\xfe\xff"
    pos += 3 if wide else 0
    length = data[pos]
    pos += 1
    if length == 255:
        (length,) = unpack_from("<H", data, pos)
        pos += 2
        if length == 65535:
            (length,) = unpack_from("<I", data, pos)
            pos += 4
    end = pos + length * (2 if wide else 1)
    _require(0 < length <= 32767 and end <= len(data), "vgp_structure", "VGP 引用长度无效")
    return data[pos:end].decode("utf-16le" if wide else "ascii"), end


def _references(data: bytes) -> list[tuple[str, str]]:
    version, count = unpack_from("<II", data)
    _require(
        version == 1 and 1 <= count <= 4096 and data.startswith(_ITEM, 8),
        "vgp_version",
        "不支持此 VGP 版本或没有关联光谱",
    )
    pos = 8 + len(_ITEM)
    refs = []
    for i in range(count):
        if i:
            _require(data[pos : pos + 2] == b"\x01\x80", "vgp_structure", "VGP 引用结构异常")
            pos += 2
        path, pos = _mfc_string(data, pos)
        guid, pos = _mfc_string(data, pos)
        refs.append((path, str(UUID(guid))))
    _require(data[pos:] == b"\0" * 4, "vgp_structure", "VGP 引用未完整解析")
    return refs


def _child(folder: Path, name: str) -> Path:
    matches = [p for p in folder.iterdir() if p.name.casefold() == name.casefold()]
    _require(matches, "vgp_missing", "缺少配套目录或 VGD 文件")
    _require(len(matches) == 1, "vgp_ambiguous", "存在多个仅大小写不同的匹配项")
    info = matches[0].lstat()
    linked = stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    _require(not linked, "vgp_path", "禁止通过链接或重解析点加载关联文件")
    return matches[0]


def _resolve(root: Path, reference: str) -> Path:
    # Accept only a direct sibling .DATA directory and one contained VGD.
    path = PureWindowsPath(reference)
    _require(
        not path.anchor
        and len(path.parts) == 2
        and not re.search(r'[:\x00-\x1f*?"<>|]', reference)
        and path.parts[0].lower().endswith(".data")
        and path.suffix.lower() == ".vgd",
        "vgp_path",
        "关联路径必须指向同级 .DATA 目录内的 VGD",
    )
    folder = _child(root, path.parts[0])
    _require(folder.is_dir(), "vgp_missing", "配套目录不存在")
    result = _child(folder, path.name)
    _require(result.is_file(), "vgp_missing", "关联项不是普通文件")
    return result


def read_vgp(path: Path) -> list[Spectrum]:
    """Read linked acquisitions only. Missing or ambiguous references are fatal."""
    path = Path(path)
    try:
        with olefile.OleFileIO(path, raise_defects=olefile.DEFECT_INCORRECT) as doc:
            _require(
                doc.exists("Contents") and doc.exists("Data Spaces/XRefs"),
                "vgp_structure",
                "缺少 VGP 工程结构",
            )
            refs = _references(_stream(doc, "Data Spaces/Contents", 4 << 20))
        result, skipped, seen = [], [], set()
        for i, (reference, guid) in enumerate(refs, start=1):
            try:
                target = _resolve(path.parent, reference)
                _require(guid not in seen, "vgp_ambiguous", "存在重复采集引用")
                seen.add(guid)
                (scan,) = read_vgd(target)
                _require(
                    scan.meta["vgd_id"] == guid, "vgp_identity", "关联文件与工程记录的采集标识不符"
                )
            except XPSError as exc:
                if exc.code not in {"vgd_technique", "vgd_dimensions", "vgd_axis", "vgd_intensity"}:
                    raise XPSError(exc.code, f"VGP 第 {i} 项，{exc.message}") from None
                skipped.append({"index": i, "code": exc.code, "message": exc.message})
                continue
            scan.meta.update({"vgp_index": i, "vgp_total": len(refs)})
            result.append(scan)
        _require(result, "vgp_empty", "工程中没有可用的一维 XPS 光谱")
        if skipped:
            for scan in result:
                scan.meta["vgp_skipped"] = skipped
        return result
    except XPSError:
        raise
    except _BAD_OLE:
        raise XPSError("vgp_structure", "无法读取 VGP 工程或引用格式") from None
