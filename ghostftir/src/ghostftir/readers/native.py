"""仪器成品谱。先核对文件头、数据块角色与字节范围，再解码数组。"""

import math
import struct

import numpy as np

from ghostftir.core import AnalysisError
from .common import MAX_POINTS, intensity_label, resolve_kind


def _require(valid, message="仪器文件头、目录或数据长度无效。"):
    if not valid:
        raise AnalysisError("invalid_native", message)


def _count(n):
    _require(type(n) is int and 3 <= n <= MAX_POINTS, "光谱声明点数不在支持范围内。")
    return n


def _slice(buf, start, size):
    _require(start >= 0 and size >= 0 and start + size <= len(buf))
    return memoryview(buf)[start:start + size]


def _axis(first, last, n):
    _require(math.isfinite(first) and math.isfinite(last) and first != last, "波数端点无效。")
    return np.linspace(first, last, _count(n))


def _no_spectrum():
    raise AnalysisError("no_spectrum", "未找到成品吸光度或透过率谱。请提供仪器生成的光谱。")


def _spa(source, data, kind, block):
    _require(data.startswith(b"Spectral Data File"))
    count = struct.unpack_from("<H", data, 294)[0]
    end = 304 + count * 16
    _require(end <= len(data))
    entries = {2: [], 3: []}
    for i in range(304, end, 16):
        key, pos, size = struct.unpack_from("<BxII", data, i)
        _require(pos + size <= len(data))
        # 102/103 为干涉图。绝不拿它们补缺失的成品谱。
        if key in entries:
            _require(pos >= end)
            entries[key].append(_slice(data, pos, size))
    if not entries[3]:
        _no_spectrum()
    if len(entries[2]) != 1 or len(entries[3]) != 1:
        raise AnalysisError("ambiguous_block", "需要包含单个谱头和唯一成品谱的 SPA。")
    if block not in (None, 1):
        raise AnalysisError("invalid_block", "SPA 文件没有指定的成品谱。")
    header, payload = entries[2][0], entries[3][0]
    n, xunit, yunit, start, stop = struct.unpack_from("<IB3xB3xff", header, 4)
    if xunit == 2 or yunit == 15:
        _no_spectrum()
    if xunit != 1:
        raise AnalysisError("unsupported_axis", "SPA 需要 cm⁻¹ 波数轴。")
    if yunit not in (16, 17):
        raise AnalysisError("unsupported_intensity", "不支持此 SPA 强度类型。")
    unit = resolve_kind("percent" if yunit == 16 else "absorbance", kind)
    _require(len(payload) == _count(n) * 4, "SPA 主谱点数与数据块长度不一致。")
    return [source.spectrum(_axis(start, stop, n), np.frombuffer(payload, "<f4"), unit,
                            block=1, role="primary", yunit=yunit)]


def _spc(source, data, kind, block):
    flags, version, technique, exp, points, first, last, traces, xu, yu = struct.unpack_from(
        "<BBBbIddIBB", data, 0)
    if version != 0x4B or technique not in {0, 4, 5} or flags & 32:
        raise AnalysisError("unsupported_variant", "需要新版小端 SPC 光谱且使用标准坐标标签。")
    if yu in (1, 130):
        _no_spectrum()
    if xu != 1:
        raise AnalysisError("unsupported_axis", "SPC 需要 cm⁻¹ 波数轴。")
    if yu not in (2, 128) and not (yu == 11 and kind == "percent"):
        raise AnalysisError("unsupported_intensity", "需要明确的吸光度或透过率单位。")
    unit = resolve_kind("absorbance" if yu == 2 else "T", kind)
    multi, separate, explicit = bool(flags & 4), bool(flags & 64), bool(flags & 128)
    _require(1 <= traces <= 4096 and (multi or traces == 1))
    _require(not separate or (multi and explicit), "SPC 独立坐标标记与文件布局冲突。")
    if block and block > traces:
        raise AnalysisError("invalid_block", "SPC 子谱编号超出范围。")
    cursor = 512
    # 独立横轴模式下，主头的 fnpts 是可选子谱目录偏移，并非点数。
    directory = points if separate else 0
    if directory:
        _require(512 <= directory <= len(data) - 12 * traces)
    if not separate:
        n = _count(points)
        if explicit:
            x = np.frombuffer(_slice(data, cursor, 4 * n), "<f4")
            cursor += 4 * n
        else:
            x = _axis(first, last, n)
    result = []
    total = 0
    for index in range(1, traces + 1):
        if directory:
            cursor, size = struct.unpack_from("<II", data, directory + (index - 1) * 12)
            _require(512 <= cursor and cursor + size <= directory)
            expected = cursor + size
        sub = _slice(data, cursor, 32)
        cursor += 32
        exponent = struct.unpack_from("<b", sub, 1)[0] if multi else exp
        if separate:
            n = _count(struct.unpack_from("<I", sub, 16)[0])
            x = np.frombuffer(_slice(data, cursor, 4 * n), "<f4")
            cursor += 4 * n
        width = 2 if flags & 1 and exponent != -128 else 4
        encoded = _slice(data, cursor, n * width)
        cursor += n * width
        if directory:
            _require(cursor == expected)
        if block is not None and block != index:
            continue
        total += n
        _require(total <= 2_000_000, "选中的 SPC 光谱总点数过多，请指定子谱。")
        if exponent == -128:
            y = np.frombuffer(encoded, "<f4")
        else:
            integer = np.frombuffer(encoded, "<i2" if width == 2 else "<i4")
            y = np.ldexp(integer.astype(float), exponent - 8 * width)
        result.append(source.spectrum(x, y, unit, name=f"{source.stem}#{index}",
                                      block=index, layout="independent" if separate else "shared",
                                      exponent=exponent))
    return result


def _opus_params(buf):
    keys = {}
    cursor = 0
    while cursor < len(buf):
        key = bytes(buf[cursor:cursor + 3])
        if key == b"END":
            return keys
        dtype, words = struct.unpack_from("<HH", buf, cursor + 4)
        cursor += 8
        field = _slice(buf, cursor, 2 * words)
        cursor += 2 * words
        if key not in (b"NPT", b"CSF", b"FXV", b"LXV", b"DXU", b"DYU", b"DPF"):
            continue
        _require(key not in keys)
        if dtype in (0, 1):
            keys[key] = struct.unpack("<i" if dtype == 0 else "<d", field)[0]
        else:
            keys[key] = bytes(field).partition(b"\0")[0].decode("latin1").strip()
    raise AnalysisError("invalid_native", "OPUS 成品谱参数缺少结束标记。")


def _opus(source, data, kind, block):
    _require(data.startswith(b"\x0a\x0a\xfe\xfe"))
    directory, capacity, count = struct.unpack_from("<III", data, 12)
    _require(0 < count <= capacity and 24 <= directory <= len(data) - 12 * count)
    spectra, params = [], {}
    for i in range(count):
        key, words, offset = struct.unpack_from("<III", data, directory + i * 12)
        _require(offset + words * 4 <= len(data))
        role, field = (key >> 10) & 127, (key >> 4) & 63
        # 只接受幅度或标量的普通二维成品谱，跳过单通道、干涉图、参考通道。
        if role not in (4, 5) or field not in (0, 1) or (key & 3) not in (0, 3):
            continue
        if ((key >> 2) & 3) not in (0, 3):
            continue
        if key >> 19:
            raise AnalysisError("unsupported_variant", "暂不支持 OPUS 系列谱和压缩数据。")
        _require(offset >= directory + 12 * count)
        payload = _slice(data, offset, 4 * words)
        if field == 1:
            params.setdefault(key & ~0x3F0, []).append(payload)
        else:
            spectra.append((key, role, payload))
    if not spectra:
        _no_spectrum()
    candidates = list(enumerate(spectra, 1))
    if block:
        candidates = [entry for entry in candidates if entry[0] == block]
        if not candidates:
            raise AnalysisError("invalid_block", "OPUS 成品谱编号超出范围。")
    elif len(candidates) > 1 and kind not in (None, "unknown"):
        candidates = [entry for entry in candidates if (entry[1][1] == 4) == (kind == "absorbance")]
        if not candidates:
            raise AnalysisError("unit_conflict", "没有指定类型的成品谱。")
    if len(candidates) != 1:
        raise AnalysisError("ambiguous_block", "OPUS 含多个成品谱，请指定谱类型或成品谱编号。")
    index, (key, role, payload) = candidates[0]
    matches = params.get(key, [])
    if len(matches) != 1 or sum(item[0] == key for item in spectra) > 1:
        raise AnalysisError("ambiguous_block", "无法唯一关联 OPUS 成品谱与参数块。")
    p = _opus_params(matches[0])
    if p.get(b"DXU") != "WN":
        raise AnalysisError("unsupported_axis", "OPUS 需要 WN 波数单位。")
    label = intensity_label(p.get(b"DYU", ""))
    if (role == 4 and label not in (None, "absorbance")) or (role == 5 and label == "absorbance"):
        raise AnalysisError("unit_conflict", "OPUS 谱类型与强度单位不一致。")
    unit = resolve_kind("absorbance" if role == 4 else label or "T", kind)
    n = _count(p[b"NPT"])
    factor = p[b"CSF"]
    _require(math.isfinite(factor) and factor != 0)
    fmt = p.get(b"DPF", 1)
    if fmt not in (1, 2):
        raise AnalysisError("unsupported_variant", "OPUS 成品谱数值编码不支持。")
    _require(len(payload) >= 4 * n, "OPUS 成品谱点数不足。")
    y = np.frombuffer(payload, "<f4" if fmt == 1 else "<i4", n).astype(float) * factor
    return [source.spectrum(_axis(p[b"FXV"], p[b"LXV"], n), y, unit,
                            block=index, role="AB" if role == 4 else "TR",
                            factor=factor, dpf=fmt)]


def read_native(source, raw, kind, block):
    reader = {"spa": _spa, "spc": _spc, "opus": _opus}[source.format]
    try:
        with np.errstate(over="raise", invalid="raise"):
            return reader(source, raw, kind, block)
    except AnalysisError:
        raise
    except (struct.error, KeyError, ValueError, TypeError, IndexError, ArithmeticError):
        raise AnalysisError("invalid_native", "无法解析仪器文件的头、参数或成品谱。") from None
