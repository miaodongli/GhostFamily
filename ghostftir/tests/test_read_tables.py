"""表格样例完全在测试沙箱合成。每行由手工设定，包含反向坐标、空位与歧义。"""

import csv
from pathlib import Path

import numpy as np
import pytest

from ghostftir.core import AnalysisError
from ghostftir.readers import read_spectra


def _book(path, sheets):
    if path.suffix == ".xls":
        import xlwt
        book = xlwt.Workbook()
        for name, rows in sheets.items():
            sheet = book.add_sheet(name)
            for i, row in enumerate(rows):
                for j, value in enumerate(row):
                    sheet.write(i, j, value)
        book.save(str(path))
    elif path.suffix == ".xlsx":
        import openpyxl
        book = openpyxl.Workbook()
        book.remove(book.active)
        for name, rows in sheets.items():
            sheet = book.create_sheet(name)
            for row in rows:
                sheet.append(row)
        book.save(path)
        book.close()
    else:
        with path.open("w", newline="", encoding="utf-8-sig") as out:
            csv.writer(out, delimiter="\t" if path.suffix == ".txt" else ",").writerows(
                next(iter(sheets.values())))
    return path


@pytest.mark.parametrize("ext", ["txt", "csv", "xls", "xlsx"])
def test_single_and_shared_and_paired(tmp_path, ext):
    path = tmp_path / ("sample." + ext)
    raw = [["波数 (cm⁻¹)", "%T"], [4000, 80], [2500, 30], [500, 95]]
    _book(path, {"one": raw})
    before = (path.stat().st_mtime_ns, path.read_bytes())
    one, = read_spectra(path)
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before
    np.testing.assert_array_equal(one.x, [500, 2500, 4000])
    np.testing.assert_array_equal(one.y, [95, 30, 80])
    assert one.kind == "percent" and one.meta["original_direction"] == "descending"

    _book(path, {"one": [["WN", "B", "C", "D"], [400, 2, 1, 8], [500, 3, 4, 9],
                         [600, 4, 5, 7]]})
    samples = read_spectra(path, kind="absorbance")
    assert len(samples) == 3 and len({s.name for s in samples}) == 3
    np.testing.assert_array_equal([s.y for s in samples], [[2, 3, 4], [1, 4, 5], [8, 9, 7]])
    assert samples[0].meta["source_sha256"] != one.meta["source_sha256"]
    _book(path, {"one": [["WN", "Abs", "WN", "%T"], [400, .5, 410, 20], [600, .4, 510, 25],
                         [800, .1, 610, 85], [None, None, 710, 80]]})
    left, right = read_spectra(path)
    assert left.kind == "absorbance" and right.kind == "percent"
    assert left.meta["rows"] == [2, 4] and right.meta["columns"] == ["C", "D"]
    np.testing.assert_array_equal(left.x, [400, 600, 800])
    np.testing.assert_array_equal(right.y, [20, 25, 85, 80])
    with pytest.raises(AnalysisError, match="冲突"):
        read_spectra(path, kind="percent")


@pytest.mark.parametrize("ext", ["xlsx", "xls"])
def test_select_after_file_authorization(tmp_path, ext, monkeypatch):
    sheets = {"one": [["X", "B", "C", "D"], [5, 2, 1, "SECRET_COLUMN"], [6, 3, 4, 9],
                      [7, 4, 5, 7], [9, 8, 9, 7]],
              "two": [["X", "Y"], [5, "SECRET_SHEET"], [6, 5], [7, 6]]}
    path = _book(tmp_path / ("many." + ext), sheets)
    selected = dict(sheets="one", columns="A:C", rows="2:4", kind="absorbance")
    with monkeypatch.context() as m:
        m.setattr(Path, "open", lambda *a, **kw: pytest.fail("limited grant must refuse before open"))
        with pytest.raises(AnalysisError) as err:
            read_spectra(path, restricted=True, **selected)
        assert err.value.code == "scope_unsupported"
    a, b = read_spectra(path, **selected)
    assert a.meta["sheet"] == "one" and b.meta["columns"] == ["A", "C"]
    np.testing.assert_array_equal(b.y, [1, 4, 5])
    with pytest.raises(AnalysisError) as err:
        read_spectra(path, kind="absorbance")
    assert "SECRET" not in str(err.value)
    other = _book(tmp_path / ("other." + ext), sheets)
    assert read_spectra(other, **selected)[0].meta["source_id"] != a.meta["source_id"]
    _book(path, {"One": [["X", "Abs"], [1, 2], [2, 3], [3, 4]],
                 "Two": [["X", "Abs"], [4, .1], [5, .2], [6, .3]]})
    assert [s.meta["sheet"] for s in read_spectra(path)] == ["One", "Two"]
    path.write_bytes(b"invalid file")
    with pytest.raises(AnalysisError, match="无法解析"):
        read_spectra(path)


@pytest.mark.parametrize(("data", "code"), [
    ("x,y\n2,4\n3,5\n4,6", "intensity_kind_required"),
    ("x,T\n2,4\n3,5\n4,6", "intensity_kind_required"),
    ("2,3,4\n3,4,5\n4,5,6", "ambiguous_columns"),
    ("x,abs\n2,3\n3,4\n3,5", "invalid_axis"),
    ("x,abs\n2,3\n4,4\n3,5", "invalid_axis"),
    ("x,abs\n2,3\n3,nan\n4,5", "invalid_row"),
    ("x,abs\n2,3\n3,\n4,5", "invalid_row"),
    ("x,abs\n2,3\n3,4\n4,SECRET", "invalid_row"),
    ("x,abs\n2,3\n3;4\n4,5", "ambiguous_columns"),
    ("Wavelength (nm),abs\n2,3\n3,4\n4,5", "unsupported_axis"),
])
def test_invalid_text_is_rejected_without_echoing_cells(tmp_path, data, code):
    path = tmp_path / "SECRET_NAME.txt"
    path.write_text(data)
    with pytest.raises(AnalysisError) as caught:
        read_spectra(path)
    assert caught.value.code == code
    assert "SECRET" not in str(caught.value)


@pytest.mark.parametrize("delimiter", [";", " ", "\t", ","])
def test_plain_two_columns(tmp_path, delimiter):
    path = tmp_path / "test.txt"
    path.write_text("# FTIR\n100 1\n200 2\n300 3".replace(" ", delimiter))
    one, = read_spectra(path, kind="transmittance")
    assert one.kind == "transmittance"
    np.testing.assert_array_equal(one.y, [1, 2, 3])


@pytest.mark.parametrize("ext", ["csv", "txt", "xls", "xlsx"])
def test_blank_record_in_body_never_drops_points(tmp_path, ext):
    rows = [["WN", "Abs"], [5, 1], [6, 2], [None, None], [8, 4]]
    path = _book(tmp_path / ("hole." + ext), {"sample": rows})
    with pytest.raises(AnalysisError) as err:
        read_spectra(path)
    assert err.value.code == "invalid_row"


def test_comment_between_points_preserves_row_identity(tmp_path):
    path = tmp_path / "coordinates.txt"
    path.write_text("# header\nWN Abs\n5 1\n6 2\n# pause\n8 4\n")
    x, = read_spectra(path)
    assert x.meta["rows"] == [3, 6]
    assert x.meta["row_runs"] == [[3, 4], [6, 6]]


def test_workbook_formulas_are_not_measurements(tmp_path):
    rows = [["WN", "Abs"], [5, 1], [6, "=SECRET()"], [8, 4]]
    path = _book(tmp_path / "formulas.xlsx", {"sample": rows})
    with pytest.raises(AnalysisError) as err:
        read_spectra(path)
    assert err.value.code == "invalid_row"
    assert "SECRET" not in str(err.value)


@pytest.mark.parametrize("tag", ["Reflectance", "反射率", "%R", "Interferogram", "Single Beam"])
def test_explicit_kind_never_relabels_known_non_spectra(tmp_path, tag):
    path = tmp_path / "bad.csv"
    path.write_text(f"WN,{tag}\n5,1\n6,2\n9,4\n", encoding="utf-8")
    with pytest.raises(AnalysisError) as err:
        read_spectra(path, kind="absorbance")
    assert err.value.code == "unsupported_intensity"


def test_invalid_options_and_scope_are_checked_before_io(tmp_path, monkeypatch):
    def forbidden(*_, **__):
        pytest.fail("must not touch input")
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", forbidden)
        patch.setattr(Path, "stat", forbidden)
        for name, options, reason in (
            ("s.xls", {"restricted": True}, "scope_unsupported"),
            ("s.xlsx", {"restricted": None}, "scope_unsupported"),
            ("s.txt", {"block": 1}, "invalid_selection"),
            ("s.spa", {"columns": "A:B"}, "invalid_selection"),
            ("s.csv", {"kind": []}, "invalid_intensity_kind"),
        ):
            with pytest.raises(AnalysisError) as err:
                read_spectra(tmp_path / name, **options)
            assert err.value.code == reason


@pytest.mark.parametrize("ext", ["xls", "xlsx"])
def test_excel_display_percent_is_not_already_percent_units(tmp_path, ext):
    path = tmp_path / ("styled." + ext)

    def make_header(label):
        if ext == "xlsx":
            import openpyxl
            book = openpyxl.Workbook()
            ws = book.active
            ws.append(["WN", label])
            for i, value in enumerate([.8, .6, .7], 2):
                ws.append([i, value])
                ws.cell(i, 2).number_format = "0.00%"
            book.save(path)
            book.close()
        else:
            import xlwt
            book = xlwt.Workbook()
            ws = book.add_sheet("sheet")
            ws.write(0, 0, "WN")
            ws.write(0, 1, label)
            style = xlwt.easyxf(num_format_str="0.00%")
            for i, value in enumerate([.8, .6, .7], 1):
                ws.write(i, 0, i + 1)
                ws.write(i, 1, value, style)
            book.save(str(path))

    make_header("%T")
    with pytest.raises(AnalysisError) as exc:
        read_spectra(path)
    assert exc.value.code == "unit_conflict"
    make_header("T")
    with pytest.raises(AnalysisError) as exc:
        read_spectra(path)
    assert exc.value.code == "intensity_kind_required"
    spectrum, = read_spectra(path, kind="transmittance")
    np.testing.assert_array_equal(spectrum.y, [.8, .6, .7])


def test_workbook_warning_does_not_echo_cell(tmp_path):
    import warnings
    import openpyxl

    path = tmp_path / "dates.xlsx"
    book = openpyxl.Workbook()
    ws = book.active
    ws.append(["WN", "Abs"])
    for i in range(3):
        ws.append([i, 912345678])
    ws["B3"].number_format = "yyyy-mm-dd"
    book.save(path)
    book.close()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(AnalysisError):
            read_spectra(path)
    assert all("912345678" not in str(item.message) for item in caught)
