"""M8.1: installed CLI, one multi-turn task, one retained area workbook."""
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from openpyxl import load_workbook
from PIL import Image
import pytest

from ghostftir.core import Spectrum
from ghostftir.fitting import fit_spectrum
from ghostftir.processing import process
from ghostftir.tasks import open_task

BASE = Path(__file__).resolve().parents[1]
from ghostftir.host import task_root

CLI = Path(sys.executable).with_name("ghostftir.exe" if os.name == "nt" else "ghostftir")
assert CLI.is_file(), "install the local package first"


def _single_fit_areas(directory, job):
    """Re-read the CSV directly and process each requested spectrum in isolation."""
    expected = {}
    for name in ("C", "D"):
        x, y = np.loadtxt(directory / f"{name}.csv", delimiter=",", skiprows=1, unpack=True)
        corrected = process(Spectrum(x, y, name=name), job["steps"]).spectrum
        fit = fit_spectrum(corrected, job["fit"]["config"])
        assert fit["status"] == "ok" and len(fit["peaks"]) == 3
        for peak in fit["peaks"]:
            expected[name, peak["id"]] = peak["area"], peak["area_window"]
    return expected


def test_five_spectra_installed_workflow(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1")
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "PYTHONPATH"):
        env.pop(name, None)

    def command(*args):
        p = subprocess.run([CLI, *args], env=env, cwd=tmp_path, capture_output=True,
                           text=True, encoding="utf-8", timeout=30)
        assert p.returncode == 0, (p.stdout, p.stderr)
        return json.loads(p.stdout)

    subprocess.run([sys.executable, BASE / "examples" / "five_spectra.py", "demo"],
                   cwd=tmp_path, env=env, check=True, timeout=30)
    demo = tmp_path / "demo"
    job = json.loads((demo / "job.json").read_text(encoding="utf8"))
    originals = {p: p.read_bytes() for p in demo.iterdir()}
    target = tmp_path / "areas.xlsx"
    token = command("start")["task"]
    try:
        first = command("plot", *(f"demo/{name}.csv" for name in "ABCDE"), "--task", token)
        assert first["version"] == 1
        run = command("run", "demo/job.json", "--task", token)
        assert run["status"] == "ok" and run["version"] == 2
        zoom = command("preview", token, "--view", "difference", "--range", "1800", "1500")
        decomposed = command("preview", token, "--view", "fit", "--sample", "D")
        previews = [Path(r["local_preview"]) for r in (first, zoom, decomposed)]
        assert len(set(previews)) == 3
        for path in previews:
            with Image.open(path) as image:
                assert image.format == "PNG"
                image.verify()

        with open_task(token) as task:
            raw = task.read(1)["samples"]
            assert len(raw) == 5 and all(not row["stages"] for row in raw.values())
            result = task.read(2)
        rows = result["samples"]
        assert set(rows) == set("ABCDE")
        assert all(row["baselines"] and row["peaks"] for row in rows.values())
        assert {s for s, row in rows.items() if "fit" in row} == {"C", "D"}
        assert len(result["differences"]) == 4
        assert {d.meta["target"] for d in result["differences"]} == set("BCDE")
        for diff in result["differences"]:
            assert diff.meta["reference"] == "A"
            spectrum = rows[diff.meta["target"]]["spectrum"]
            np.testing.assert_array_equal(diff.x, spectrum.x)
            np.testing.assert_allclose(diff.y, spectrum.y - rows["A"]["spectrum"].y, atol=1e-12)

        assert command("export", token, "--table", "areas", "--sample", "C",
                       "--sample", "D", "-o", target.name)["saved"]
    finally:
        assert command("end", token)["status"] == "ended"

    assert not any(path.exists() for path in previews)
    assert not list((task_root()).iterdir())
    assert {p for p in tmp_path.rglob("*") if p.is_file()} == set(originals) | {target}
    assert {p: p.read_bytes() for p in originals} == originals

    expected = _single_fit_areas(demo, job)
    book = load_workbook(target, read_only=True, data_only=True)
    try:
        assert book.sheetnames == ["areas"]
        header, *records = list(book.active.values)
        assert len(records) == len(expected) == 6
        for record in records:
            row = dict(zip(header, record))
            full, window = expected.pop((row["sample"], row["id"]))
            assert row["status"] == "ok" and row["version"] == 2
            assert row["area_unit"] == "absorbance·cm^-1"
            assert row["area"] > 0 and row["area_window"] > 0
            assert row["area"] == pytest.approx(full, rel=1e-10)
            assert row["area_window"] == pytest.approx(window, rel=1e-10)
        assert not expected
    finally:
        book.close()
