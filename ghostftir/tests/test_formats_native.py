"""按公开格式说明手工生成二进制小样。不存在用户文件、仪器文件或联网请求。"""

from struct import pack, pack_into

import numpy as np
import pytest

from ghostftir.core import AnalysisError
from ghostftir.readers import read_spectra


def _read(tmp_path, ext, data, **kwargs):
    path = tmp_path / ("lab." + ext)
    path.write_bytes(data)
    return read_spectra(path, **kwargs)


def _spa(unit=17, with_spectrum=True, ifg=False):
    header = bytearray(64)
    pack_into("<I", header, 4, 4)
    header[8] = 1
    header[12] = unit
    pack_into("<ff", header, 16, 2500, 1000)
    blocks = [(2, header)]
    if with_spectrum:
        blocks.append((3, pack("<4f", .25, .5, .125, .75)))
    if ifg:
        blocks += [(102, pack("<4f", 1, 2, 3, 4)), (103, pack("<4f", 9, 8, 7, 6))]
    out = bytearray(512)
    out[:18] = b"Spectral Data File"
    pack_into("<H", out, 294, len(blocks))
    for index, (key, blob) in enumerate(blocks):
        pos = 304 + index * 16
        out[pos] = key
        pack_into("<I", out, pos + 2, len(out))
        pack_into("<I", out, pos + 6, len(blob))
        out.extend(blob)
    return out


@pytest.mark.parametrize(("unit", "kind", "ifg"), [(16, "percent", True), (17, "absorbance", False)])
def test_spa_primary_only(tmp_path, unit, kind, ifg):
    payload = _spa(unit, ifg=ifg)
    s, = _read(tmp_path, "SPA", payload)
    assert s.kind == kind and s.meta["role"] == "primary"
    np.testing.assert_array_equal(s.x, [1000, 1500, 2000, 2500])
    np.testing.assert_array_equal(s.y, [.75, .125, .5, .25])
    pack_into("<I", payload, 512 + 4, 8)
    with pytest.raises(AnalysisError, match="点数"):
        _read(tmp_path, "spa", payload)


@pytest.mark.parametrize("payload", [
    _spa(with_spectrum=False, ifg=True), _spa(unit=15), _spa(unit=11), _spa()[:-1],
])
def test_spa_requires_finished_valid_spectrum(tmp_path, payload):
    with pytest.raises(AnalysisError):
        _read(tmp_path, "spa", payload, kind="percent")


def _spc(mode, encoding="float", unit=2):
    header = bytearray(512)
    many = mode != "single"
    flags = {"single": 0, "shared": 0x84, "independent": 0xC4, "indexed": 0xC4}[mode]
    header[0] = flags | int(encoding == "i16")
    header[1] = 0x4B
    header[2] = 4
    header[3] = 128 if encoding == "float" else 2
    pack_into("<I", header, 4, 0 if flags & 64 else 3)
    pack_into("<dd", header, 8, 1000, 1200)
    pack_into("<I", header, 24, 2 if many else 1)
    header[28:30] = bytes([1, unit])
    if mode == "shared":
        header.extend(pack("<3f", 1000, 1080, 1200))
    pointers = []
    for trace in range(2 if many else 1):
        sub = bytearray(32)
        x = [1000, 1120, 1200] if not trace else [1100, 1200, 1400, 1600]
        if flags & 64:
            pack_into("<I", sub, 16, len(x))
            sub.extend(pack(f"<{len(x)}f", *x))
        sub[1] = header[3] if many else 0
        sub[2] = trace
        n = len(x) if flags & 64 else 3
        if encoding == "float":
            sub.extend(pack(f"<{n}f", *range(1 + trace, n + 1 + trace)))
        elif encoding == "i16":
            sub.extend(pack("<3h", 16384, -16384, 8192))
        else:
            sub.extend(pack("<3i", 1073741824, -1073741824, 536870912))
        pointers.append(pack("<IIf", len(header), len(sub), float(trace)))
        header.extend(sub)
    if mode == "indexed":
        pack_into("<I", header, 4, len(header))
        header.extend(b"".join(pointers))
    return header


@pytest.mark.parametrize("encoding", ["float", "i16", "i32"])
def test_spc_single_scaling(tmp_path, encoding):
    raw = _spc("single", encoding)
    s, = _read(tmp_path, "spc", raw)
    np.testing.assert_array_equal(s.x, [1000, 1100, 1200])
    np.testing.assert_array_equal(s.y, [1, 2, 3] if encoding == "float" else [1, -1, .5])
    with pytest.raises(AnalysisError):
        _read(tmp_path, "spc", raw[:-1])


@pytest.mark.parametrize("mode", ["shared", "independent", "indexed"])
def test_spc_multiple_preserves_original_coordinates(tmp_path, mode):
    raw = _spc(mode)
    a, b = _read(tmp_path, "spc", raw)
    assert a.meta["block"] == 1 and b.meta["block"] == 2
    np.testing.assert_array_equal(a.y, [1, 2, 3])
    if mode == "shared":
        np.testing.assert_array_equal(a.x, [1000, 1080, 1200])
        np.testing.assert_array_equal(b.x, a.x)
        np.testing.assert_array_equal(b.y, [2, 3, 4])
    else:
        np.testing.assert_array_equal(a.x, [1000, 1120, 1200])
        np.testing.assert_array_equal(b.x, [1100, 1200, 1400, 1600])
        np.testing.assert_array_equal(b.y, [2, 3, 4, 5])
    selected, = _read(tmp_path, "spc", raw, block=2)
    np.testing.assert_array_equal(selected.y, b.y)
    with pytest.raises(AnalysisError):
        _read(tmp_path, "spc", raw[:-3])


def test_spc_requires_explicit_transmission_scale(tmp_path):
    raw = _spc("single", unit=128)
    with pytest.raises(AnalysisError, match="透过率"):
        _read(tmp_path, "spc", raw)
    s, = _read(tmp_path, "spc", raw, kind="percent")
    assert s.kind == "percent"
    raw[1] = 0x4C
    with pytest.raises(AnalysisError, match="小端"):
        _read(tmp_path, "spc", raw, kind="percent")


def _opus(*roles, dtype=1, dyu=None):
    status = (
        b"NPT\0" + pack("<HHi", 0, 2, 4)
        + b"FXV\0" + pack("<HHd", 1, 4, 1700)
        + b"LXV\0" + pack("<HHd", 1, 4, 1670)
        + b"CSF\0" + pack("<HHd", 1, 4, .125)
        + b"DXU\0" + pack("<HH4s", 2, 2, b"WN")
        + b"DPF\0" + pack("<HHi", 0, 2, dtype)
    )
    if dyu is not None:
        status += b"DYU\0" + pack("<HH4s", 2, 2, dyu)
    status += b"END\0" + bytes(4)
    groups = []
    for role in roles:
        code = {"AB": 0x100F, "TR": 0x140F, "IFG": 0x807, "SM": 0x407, "RF": 0x40B}[role]
        y = [1, 2, 3, 4] if role == "AB" else [7, 6, 5, 4]
        groups += [(code + 16, status), (code, pack("<4f" if dtype == 1 else "<4i", *y))]
    data = bytearray(256)
    data[:4] = b"\n\n\xfe\xfe"
    pack_into("<diii", data, 4, 0.92, 24, 16, len(groups) + 1)
    pack_into("<iii", data, 24, 0x3400, 48, 24)
    for i, (code, payload) in enumerate(groups, 1):
        pack_into("<iii", data, 24 + 12 * i, code, len(payload) // 4, len(data))
        data.extend(payload)
    return data


@pytest.mark.parametrize("dtype", [1, 2])
def test_opus_produced_spectra_only(tmp_path, dtype):
    raw = _opus("SM", "IFG", "AB", "RF", dtype=dtype)
    s, = _read(tmp_path, "0", raw)
    assert s.kind == "absorbance" and s.meta["role"] == "AB"
    np.testing.assert_array_equal(s.x, [1670, 1680, 1690, 1700])
    np.testing.assert_array_equal(s.y, [.5, .375, .25, .125])
    with pytest.raises(AnalysisError):
        _read(tmp_path, "opus", raw[:-1])


def test_opus_transmission_requires_declared_scale(tmp_path):
    raw = _opus("TR")
    with pytest.raises(AnalysisError, match="透过率"):
        _read(tmp_path, "opus", raw)
    s, = _read(tmp_path, "opus", raw, kind="transmittance")
    np.testing.assert_array_equal(s.y, [.5, .625, .75, .875])
    percent, = _read(tmp_path, "opus", _opus("TR", dyu=b"%T"))
    assert percent.kind == "percent"
    with pytest.raises(AnalysisError, match="冲突"):
        _read(tmp_path, "opus", _opus("TR", dyu=b"%T"), kind="transmittance")


def test_opus_choose_one_representation(tmp_path):
    raw = _opus("AB", "TR")
    with pytest.raises(AnalysisError, match="多个"):
        _read(tmp_path, "opus", raw)
    s, = _read(tmp_path, "opus", raw, block=1)
    assert s.kind == "absorbance"
    selected, = _read(tmp_path, "opus", raw, kind="transmittance")
    assert selected.kind == "transmittance" and selected.meta["block"] == 2
    with pytest.raises(AnalysisError, match="唯一关联"):
        _read(tmp_path, "opus", _opus("AB", "AB"), block=2)
    with pytest.raises(AnalysisError, match="成品"):
        _read(tmp_path, "opus", _opus("IFG", "SM", "RF"), kind="absorbance")


@pytest.mark.parametrize("ext", ["spa", "spc", "opus", "000"])
def test_truncated_native_headers(tmp_path, ext):
    with pytest.raises(AnalysisError) as caught:
        _read(tmp_path, ext, b"PRIVATE")
    assert "PRIVATE" not in str(caught.value)
