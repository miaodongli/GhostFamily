"""DataSpace parser checks. Real spectra stay outside this project."""

import io
from struct import pack
from uuid import UUID

import numpy as np
import pytest

from ghostxps import XPSError, read
from ghostxps import avantage as av

IDENTITY = UUID("edbe8837-408e-4a9b-9bb1-6b2f8d150aea")


def properties(settings):
    fields = {3: pack("<I16s", 72, IDENTITY.bytes_le)}
    for pid, number in settings.items():
        fields[pid] = pack("<Ii", 3, number) if type(number) is int else pack("<If", 4, number)
    table = b"".join(
        pack("<II", pid, 8 + len(fields) * 8 + sum(map(len, list(fields.values())[:i])))
        for i, pid in enumerate(fields)
    )
    values = table + b"".join(fields.values())
    return (
        b"\xfe\xff"
        + bytes(22)
        + pack("<I", 1)
        + bytes(16)
        + pack("<III", 48, 8 + len(values), len(fields))
        + values
    )


class DataSpace(dict):
    root = type("Entry", (), {"clsid": av._DATASPACE})

    def get_size(self, name):
        return len(self[name])

    def openstream(self, name):
        return io.BytesIO(self[name])


def fixture(**updates):
    p = {4: 1, 105: 1234.1, 316: 1, 305: 0.05, 306: 3}
    p.update({int(k): v for k, v in updates.items()})
    p = {k: v for k, v in p.items() if v is not None}
    return DataSpace(
        {
            "VersionInfo": pack("<I", 0x20001),
            "VGSpaceAxes": pack("<II", 0x20000, 1)
            + pack("<IH", 2, 0) * 3
            + pack("<IddBI", 3, 1000.0, 0.2, 1, 1),
            "VGDataAxes": pack("<6I", 0x20000, 1, 0, 2, 1, 0),
            "VGData": pack("<3d", 3.0, 5.0, 4.0),
            av._STANDARD: properties(p),
        }
    )


def test_native_and_decimal_precision():
    s = av._scan(fixture(), "a")
    assert s.energy == "BE" and s.unit == "counts"
    assert s.meta["dwell_s"] == 0.05
    assert s.meta["photon_ev_stored"] == float(np.float32(1234.1))
    np.testing.assert_allclose(s.x, [234.1, 233.9, 233.7])
    np.testing.assert_array_equal(s.y, [3.0, 5.0, 4.0])
    assert s.meta["vgd_id"] == str(IDENTITY)
    s = av._scan(fixture(**{"105": None}), "a")
    assert s.energy == "KE" and "warning" in s.meta
    np.testing.assert_allclose(s.x, [1000.0, 1000.2, 1000.4])


@pytest.mark.parametrize(
    "fields,code",
    [
        ({"4": 2}, "vgd_technique"),
        ({"103": 20}, "vgd_technique"),
        ({"4": None}, "vgd_technique"),
        ({"12": 18}, "vgd_intensity"),
        ({"307": 0.5}, "vgd_correction"),
        ({"316": 8}, "vgd_scale"),
    ],
)
def test_reject_unknown_scientific_inputs(fields, code):
    with pytest.raises(XPSError) as caught:
        av._scan(fixture(**fields), "a")
    assert caught.value.code == code


@pytest.mark.parametrize(
    "stream", ["VersionInfo", "VGData", "VGDataAxes", "VGSpaceAxes", av._STANDARD]
)
def test_reject_truncated_stream(stream):
    d = fixture()
    d[stream] = d[stream][:-1]
    with pytest.raises(XPSError):
        av._scan(d, "a")


@pytest.mark.parametrize("ext", ["vgp", "vgd"])
def test_reject_renamed_table(tmp_path, ext):
    f = tmp_path / ("survey." + ext)
    f.write_bytes(b"BE,Counts\n100,1\n99,2\n")
    with pytest.raises(XPSError):
        read(f)


def test_read_wide_and_narrow_records():
    guid = "{" + str(IDENTITY) + "}"
    for wide, name in ((True, r".\样品.DATA\测试.VGD"), (False, r".\A.DATA\B.VGD")):

        def string(s, wide=wide):
            return (
                (b"\xff\xfe\xff" if wide else b"")
                + bytes([len(s)])
                + s.encode("utf-16le" if wide else "ascii")
            )

        data = pack("<II", 1, 1) + av._ITEM + string(name) + string(guid) + bytes(4)
        assert av._references(data) == [(name, str(IDENTITY))]
        with pytest.raises(XPSError):
            av._references(data[:-1])


def test_project_path_resolution(tmp_path):
    folder = tmp_path / "Sample.DATA"
    folder.mkdir()
    f = folder / "A.VGD"
    f.touch()
    assert av._resolve(tmp_path, "sample.data/a.vgd") == f
    for name in (
        "dir.DATA/file.VGD",
        r"..\Sample.DATA\A.VGD",
        r"C:\Sample.DATA\A.VGD",
        r"\\machine\share\Sample.DATA\A.VGD",
        "Sample.DATA/B.VGD",
        "Sample.DATA/foo.csv",
    ):
        with pytest.raises(XPSError):
            av._resolve(tmp_path, name)
    try:
        (folder / "B.VGD").symlink_to(f)
        reference = "Sample.DATA/B.VGD"
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        # 普通 Windows 账号没有创建文件符号链接的权限，改用真实目录联接。
        import _winapi
        _winapi.CreateJunction(str(folder), str(tmp_path / "Link.DATA"))
        reference = "Link.DATA/A.VGD"
    with pytest.raises(XPSError) as caught:
        av._resolve(tmp_path, reference)
    assert caught.value.code == "vgp_path"
    if not (folder / "a.vgd").exists():  # case-sensitive filesystem
        (folder / "a.vgd").touch()
        with pytest.raises(XPSError) as caught:
            av._resolve(tmp_path, "Sample.DATA/A.VGD")
        assert caught.value.code == "vgp_ambiguous"
