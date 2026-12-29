"""Small synthetic ISO 14976 fixtures. Runtime tests need no downloaded spectra."""

import numpy as np
import pytest

from ghostxps.model import XPSError
from ghostxps.readers import read


def block(
    *,
    irregular=False,
    technique="XPS",
    mode="NORM",
    channel="counts",
    species="C",
    transition="1s",
    energy="Binding Energy",
    units="eV",
):
    contents = [
        "SCAN",
        "same sample",
        "2021",
        "9",
        "3",
        "0",
        "1",
        "0",
        "0",
        "1",
        "Calib M = 286 A = 285 BE ADD",
        technique,
    ]
    if mode == "MAP":
        contents += ["24", "8"]
    contents += ["3", "Al K-alpha", "1486.6", "150", "2", "2"]
    if mode == "MAP":
        contents += ["30", "30"]
    contents += [
        "45",
        "0",
        "FAT",
        "20",
        "1",
        "4.1",
        "0",
        "2",
        "2",
        "0",
        "90",
        species,
        transition,
        "-1",
    ]
    if irregular:
        contents += ["3", energy, units, "position 1", channel, "position 2", "cps"]
        array = [280, 3, 5, 280.1, 7, 9, 280.4, 1, 8]
        extremes = [280, 280.4, 1, 7, 5, 9]
    else:
        contents += [
            energy,
            units,
            "290",
            "-0.1",
            "2",
            "Counts",
            channel,
            "Transmission",
            "d",
        ]
        array = [3, 5, 7, 9, 1, 8]
        extremes = [1, 7, 5, 9]
    contents += [
        "pulse counting",
        "10",
        "1",
        "0",
        "1e37",
        "0",
        "0",
        "1",
        "Pressure",
        "Pa",
        "1.0E-6",
        "comment",
        str(len(array)),
        *map(str, extremes),
        *map(str, array),
    ]
    return contents


def fixture(tmp_path, blocks, *, mode="NORM", scan="REGULAR", mutate=None):
    parts = [
        "VAMAS Surface Chemical Analysis Standard Data Transfer Format 1988 May 4",
        "test",
        "analyzer",
        "op",
        "experiment",
        "2",
        "",
        "ignored",
        mode,
        scan,
        "1",
    ]
    if mode == "MAP":
        parts += ["2", "8", "8"]
    parts += ["1", "Temperature", "K", "0", "0", "1", "1", "extra", str(len(blocks))]
    for b in blocks:
        parts.extend(b)
    parts.append("end of experiment")
    if mutate:
        mutate(parts)
    path = tmp_path / "scan.NPL"
    path.write_text("\r\n".join(parts) + "\r\n", encoding="utf-8-sig", newline="")
    return path


def test_repeat_scans_preserve_ordinal_not_transmission(tmp_path):
    path = fixture(tmp_path, [block(channel="d"), block(channel="d")])
    s1, s2 = read(path)
    assert s1.label == s2.label == "C 1s"
    assert s1.id != s2.id and read(path)[0].id == s1.id
    assert s1.meta["ordinal"] == 1 and s2.meta["block"] == 2
    assert s1.meta["calibration_note"] and s1.shift == 0
    assert s1.unit == "counts" and s1.energy == "BE"
    assert s1.meta["photon_ev"] == 1486.6
    assert s1.meta["variables"] == [["Temperature", "K", "3"]]
    np.testing.assert_allclose(s1.x, [290, 289.9, 289.8])
    np.testing.assert_array_equal(s1.y, [3, 7, 1])


def test_irregular_axis_and_independent_channels(tmp_path):
    path = fixture(tmp_path, [block(irregular=True, energy="Kinetic Energy")], scan="IRREGULAR")
    a, b = read(path)
    assert a.energy == "KE" and a.unit == "counts" and b.unit == "cps"
    np.testing.assert_array_equal(a.x, [280, 280.1, 280.4])
    np.testing.assert_array_equal(b.x, a.x)
    np.testing.assert_array_equal(a.y, [3, 7, 1])
    np.testing.assert_array_equal(b.y, [5, 9, 8])
    assert a.meta["channel"] == 1 and b.meta["channel"] == 2


def test_map_points_not_merged(tmp_path):
    path = fixture(tmp_path, [block(mode="MAP"), block(mode="MAP")], mode="MAP")
    first, second = read(path)
    assert first.id != second.id
    assert first.meta["position"] == ["24", "8"]


@pytest.mark.parametrize(
    "bad",
    [
        block(technique="AES"),
        block(channel="ampere"),
        block(energy="Energy"),
        block(units="keV"),
    ],
)
def test_unsupported_member_rejects_entire_file(tmp_path, bad):
    with pytest.raises(XPSError, match="第 2 块"):
        read(fixture(tmp_path, [block(), bad]))


@pytest.mark.parametrize(
    "index,value",
    [
        (-2, "nan"),
        (-2, "1E37"),
        (-12, "5"),
        (-12, "8"),
        (-1, ""),
        (-1, "123"),
        (0, "x,y"),
        (8, "MAPDP"),
        (9, "MAPPING"),
    ],
)
def test_invalid_shape_units_and_truncation(tmp_path, index, value):
    path = fixture(tmp_path, [block()], mutate=lambda a: a.__setitem__(index, value))
    with pytest.raises(XPSError):
        read(path)


def test_wrong_extension_cannot_turn_csv_into_spectrum(tmp_path):
    path = tmp_path / "foo.vms"
    path.write_text("x,y\n1,2\n2,3\n")
    with pytest.raises(XPSError):
        read(path)
