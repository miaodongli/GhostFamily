"""M7.2. Conditions tables round-trip independently of fitted parameters."""
import csv

import numpy as np
import pytest
from openpyxl import load_workbook

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.fitting import fit_spectrum, normalize_config
from ghostftir.templates import read_template, template_rows, write_template
from ghostftir.export import export_bytes


@pytest.fixture
def config():
    return {
        "range": [1400, 1500], "max_nfev": 350,
        "peaks": [
            {"id": "峰1", "shape": "gaussian", "center": 1430., "height": .3786055317156023,
             "fwhm": 10., "fixed": ["fwhm", "center"], "bounds": {"height": [0, 10]}},
            {"shape": "lorentzian", "center": 1460., "height": 1., "fwhm": 11.,
             "bounds": {"center": [1440., 1480.], "fwhm": [8, None]}},
        ],
    }


@pytest.mark.parametrize("fmt", ["xlsx", "csv"])
def test_worker_template_payload_roundtrip(fmt, config, tmp_path):
    out = {"samples": {"A": {"fit": {"config": config}}}}
    target = tmp_path / f"conditions.{fmt}"
    target.write_bytes(export_bytes(out, fmt, table="template"))
    assert read_template(target) == normalize_config(config)


@pytest.mark.parametrize("suffix", [".xlsx", ".csv"])
def test_roundtrip_conditions_reproduce_fit(suffix, config, tmp_path):
    dest = tmp_path / ("条件" + suffix)
    write_template(dest, config)
    from_table = read_template(dest)
    assert from_table == normalize_config(config)
    x = np.arange(1400., 1501.)
    y = .7 * np.exp(-4 * np.log(2) * ((x - 1430) / 10)**2) + .5 / (1 + ((x - 1462) / 6)**2)
    s = Spectrum(x, y)
    assert fit_spectrum(s, config) == fit_spectrum(s, from_table)
    assert fit_spectrum(s, from_table)["status"] == "ok"
    assert template_rows(from_table)[0]["fixed"] == "fwhm,center"
    assert list(tmp_path.iterdir()) == [dest]
    if suffix == ".xlsx":
        wb = load_workbook(dest, read_only=True)
        try:
            assert wb.sheetnames == ["fit"]
            header, first, second = list(wb.active.values)
            assert first[header.index("id")] == "峰1"
            assert second[header.index("shape")] == "lorentzian"
            assert "area" not in header
        finally:
            wb.close()
    else:
        with dest.open(encoding="utf-8-sig", newline="") as src:
            a, b = csv.DictReader(src)
            assert a["fixed"] == "fwhm,center"
            assert b["fwhm_max"] == ""


@pytest.mark.parametrize("suffix", [".xlsx", ".csv"])
def test_preserve_existing_and_cleanup_temporary_files(suffix, config, tmp_path):
    target = tmp_path / ("existing" + suffix)
    target.write_bytes(b"keep")
    with pytest.raises(AnalysisError, match="已存在"):
        write_template(target, config)
    assert target.read_bytes() == b"keep" and list(tmp_path.iterdir()) == [target]
    with pytest.raises(AnalysisError, match="无法写入"):
        write_template(tmp_path / "missing" / target.name, config)
    assert list(tmp_path.iterdir()) == [target]
    write_template(target, config, overwrite=True)
    assert read_template(target) == normalize_config(config)
    assert list(tmp_path.iterdir()) == [target]


def test_invalid_and_missing_templates(config, tmp_path):
    for path in [tmp_path / "file.csv", tmp_path / "file.xlsx"]:
        with pytest.raises(AnalysisError):
            read_template(path)
        path.write_text("not a template")
        with pytest.raises(AnalysisError):
            read_template(path)
    with pytest.raises(AnalysisError, match="CSV"):
        write_template(tmp_path / "wrong.pdf", config)


@pytest.mark.parametrize("change", ["sheet", "formula", "inconsistent", "id", "bounds"])
def test_invalid_spreadsheets_are_rejected(change, config, tmp_path):
    path = tmp_path / "template.xlsx"
    write_template(path, config)
    book = load_workbook(path)
    try:
        sheet = book.active
        keys = list(template_rows(config)[0])
        if change == "sheet":
            book.create_sheet()
        else:
            key, val = {"formula": ("center", "=1+1"), "inconsistent": ("max_nfev", 10),
                        "id": ("id", "-1"), "bounds": ("fwhm_min", 12)}[change]
            sheet.cell(3, keys.index(key) + 1, val)
        book.save(path)
    finally:
        book.close()
    with pytest.raises(AnalysisError):
        read_template(path)


def test_failed_save_never_leaves_temporary_file(monkeypatch, tmp_path, config):
    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr("ghostftir.templates.publish_new", denied)
    with pytest.raises(AnalysisError, match="无法写入"):
        write_template(tmp_path / "fail.csv", config)
    assert list(tmp_path.iterdir()) == []
