import csv
from pathlib import Path
import json
import runpy
import socket

import numpy as np
from openpyxl import load_workbook
from PIL import Image
import pytest

from ghostftir import AnalysisError
from ghostftir.application import run_job
from ghostftir.export import export, records
from ghostftir.preview import make_figure
from ghostftir import tasks

DEMO = Path(__file__).resolve().parents[1] / "examples" / "five_spectra.py"


@pytest.fixture
def demo(tmp_path):
    base = tmp_path / "demo"
    return runpy.run_path(str(DEMO))["make_demo"](base), base


def test_end_to_end(demo, tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("an analysis attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    job, base = demo
    initial = {p.name:p.read_bytes() for p in base.iterdir()}
    out = run_job(job, base=base)
    assert not out["errors"]
    assert len(out["differences"]) == 4
    assert len(out["comparisons"]) == 16
    assert all(r["status"] == "matched" for r in out["comparisons"])
    for diff in out["differences"]:
        b = out["samples"][diff.meta["target"]]["spectrum"]
        a = out["samples"]["A"]["spectrum"]
        np.testing.assert_array_equal(diff.y, b.y - a.y)
    output = tmp_path / "areas.xlsx"
    export(out, output, table="areas")
    book = load_workbook(output, read_only=True, data_only=True)
    assert book.sheetnames == ["areas"]
    values = list(book.active.values)
    book.close()
    assert len(values) == 7
    for name in ("C", "D"):
        fit = out["samples"][name]["fit"]
        assert fit["status"] == "ok"
        direct = run_job({"inputs":[name + ".csv"], "fit":{"config":job["fit"]["config"]}},
                         base=base)["samples"]["S1"]["fit"]
        rows = [dict(zip(values[0],r)) for r in values[1:] if r[values[0].index("sample")] == name]
        np.testing.assert_allclose([r["area"] for r in rows],
                                   [p["area"] for p in direct["peaks"]], rtol=1e-14)
    assert {p.name:p.read_bytes() for p in base.iterdir()} == initial


def test_no_automatic_processing_and_unknown_kind(tmp_path):
    file = tmp_path / "x.csv"
    file.write_text("Wavenumber,%T\n1702,70\n1701,10\n1700,90\n")
    result = run_job({"inputs":[file]})
    first = result["samples"]["S1"]
    assert first["raw"].kind == "percent"
    assert not first["stages"] and not first["peaks"]
    fig = make_figure(result, view="raw")
    assert fig.axes[0].xaxis_inverted()
    np.testing.assert_array_equal(fig.axes[0].lines[0].get_ydata(), [90,10,70])
    file.write_text("1702,70\n1701,10\n1700,90\n")
    with pytest.raises(AnalysisError, match="没有可用"):
        run_job({"inputs":[file]})


def test_isolated_failures(demo):
    job, base = demo
    job["inputs"][3]["steps"] = [{"op":"resample","step":1,"region":[1301,1501]}]
    job["inputs"][4]["steps"] = [{"op":"asls","max_iter":1,"tol":1e-20}]
    result = run_job(job,base=base)
    assert result["samples"]["E"]["blocked"] == "baseline_not_converged"
    assert "spectrum" not in result["samples"]["E"]
    assert not result["samples"]["E"]["peaks"]
    assert result["samples"]["C"]["fit"]["status"] == "ok"
    assert result["samples"]["D"]["fit_failure"]
    assert list(records(result,"areas"))[-1]["status"] == "failed"
    job["detect_stage"] = 22
    assert run_job(job,base=base)["samples"]["C"]["fit"]["status"] == "ok"


def test_display_is_independent(demo, tmp_path):
    job, base = demo
    out = run_job(job,base=base)
    spectra = [row["spectrum"].y.copy() for row in out["samples"].values()]
    for view in ["raw", "stack", "spectrum", "baseline", "peaks", "difference", "fit"]:
        names = ["C"] if view in ("baseline", "fit", "peaks") else None
        fig = make_figure(out,view=view,samples=names,region=[1500,1800])
        assert fig.axes[0].get_xlim() == (1800,1500)
        assert len(fig.axes) == (2 if view == "fit" else 1)
        fig.clear()
    path = tmp_path / "zoom.png"
    export(out,path,view="peaks",samples=["C"],region=[1800,1500],max_labels=1)
    with Image.open(path) as image:
        assert image.format == "PNG" and image.width > 500
    for original,row in zip(spectra,out["samples"].values()):
        np.testing.assert_array_equal(original,row["spectrum"].y)
    export(out,tmp_path / "table.csv",table="difference",samples=["B","A"])
    with (tmp_path / "table.csv").open(encoding="utf-8-sig") as stream:
        data = list(csv.DictReader(stream))
    assert len(data) == 701
    assert data[0]["target"] == "B" and data[-1]["reference"] == "A"
    assert float(data[0]["wavenumber_cm-1"]) == 1300
    assert float(data[-1]["wavenumber_cm-1"]) == 2000
    np.testing.assert_array_equal([float(r["intensity"]) for r in data],out["differences"][0].y)


def test_stage_selection_and_template(demo,tmp_path):
    job,base = demo
    job.update(measure_stage=2, detect_stage=3)
    job["steps"].append({"op":"derivative","order":2})
    result = run_job(job,base=base)
    assert not result["errors"]
    assert result["samples"]["C"]["detected"].kind == "derivative2"
    assert result["samples"]["C"]["spectrum"].kind == "absorbance"
    record = next(records(result,"comparisons"))
    assert record["target_steps"][-1]["op"] == "derivative"
    assert record["delta_height"] is None
    file = tmp_path / "conditions.xlsx"
    export(result,file,table="template",samples=["C"])
    job["fit"] = {"samples":["C"],"template":file}
    assert run_job(job,base=base)["samples"]["C"]["fit"] == result["samples"]["C"]["fit"]


def test_versions_and_cleanup(demo,tmp_path,monkeypatch):
    job,base = demo
    monkeypatch.setenv("XDG_RUNTIME_DIR",str(tmp_path))
    a,b = tasks.start(),tasks.start()
    with tasks.open_task(a) as task:
        task.save(run_job(job,base=base))
    with tasks.open_task(a) as task:
        rerun = {"inputs":[{"id":n,"from":{"version":1,"sample":n}} for n in "AB"],
                 "compare":{"reference":"A","difference":{"k":1.25}}}
        task.save(run_job(rerun,prior=task.read))
        assert task.read()["differences"][0].meta["k"] == 1.25
        assert task.read(1)["differences"][0].meta["k"] == 1
        task.close()
    with pytest.raises(AnalysisError):
        with tasks.open_task(a):
            pytest.fail("reopened closed analysis")
    with pytest.raises(KeyboardInterrupt):
        with tasks.open_task(b):
            raise KeyboardInterrupt()
    assert not any(tasks._root().iterdir())


def test_failure_recovery_and_output_protection(demo,tmp_path,monkeypatch):
    job,base = demo
    out = run_job(job,base=base)
    before = {f.name:f.read_bytes() for f in base.iterdir()}
    with pytest.raises(AnalysisError):
        export(out,base / "A.csv",table="bands")
    with pytest.raises(AnalysisError):
        export(out,base / "other.xlsx",table="areas",samples=["A"])
    assert before == {f.name:f.read_bytes() for f in base.iterdir()}
    monkeypatch.setenv("XDG_RUNTIME_DIR",str(tmp_path))
    idle = tasks.start()
    stale = tasks.start()
    (tasks._root()/stale/"active").touch()
    with tasks.open_task(idle) as task:
        tasks.recover()
        assert task.path.exists() and not (tasks._root()/stale).exists()
        task.close()
    with pytest.raises(RuntimeError):
        with tasks.open_task(tasks.start()):
            raise RuntimeError()
    assert not any(tasks._root().iterdir())


@pytest.mark.parametrize("mode,extra,expected,blocked", [
    ("sequential", {}, [("D", "C"), ("E", "D")], [["B", "A"], ["C", "B"]]),
    ("custom", {"pairs": [["C", "B"], ["D", "A"]]}, [("D", "A")], [["C", "B"]]),
    ("reference", {"reference": "B"}, [], [[s, "B"] for s in "ACDE"]),
])
def test_missing_input_does_not_change_pairing(demo, mode, extra, expected, blocked):
    job, base = demo
    job["inputs"][1]["path"] = "missing.csv"
    job["compare"] = {"mode": mode, "difference": {}, **extra}
    out = run_job(job, base=base)
    assert [(d.meta["target"], d.meta["reference"]) for d in out["differences"]] == expected
    assert [e["sample"] for e in out["errors"] if e["code"] == "blocked_input"] == blocked
    assert all((c["target"], c["reference"]) in expected for c in out["comparisons"])


def test_candidates_preview_shows_rejections_without_promoting_them(demo):
    job, base = demo
    job["peaks"]["limit"] = 1
    result = run_job(job, base=base)
    names = ["A"]
    fig = make_figure(result, view="candidates", samples=names)
    labels = fig.axes[0].get_legend_handles_labels()[1]
    assert "Filtered" in labels and "Selected" in labels
    assert len(list(records(result, "peaks", samples=names))) == 1
    assert len(list(records(result, "candidates", samples=names))) >= 3


def test_original_after_reusing_a_processed_curve(demo):
    job, base = demo
    old = run_job(job, base=base)
    new = run_job({"inputs": [{"id": "X", "from": {"version": 1, "sample": "A"}}],
                   "steps": []}, prior=lambda version: old)
    raw = [r["intensity"] for r in records(new, "raw")]
    measured = [r["intensity"] for r in records(new, "curves", step=0)]
    np.testing.assert_array_equal(raw, old["samples"]["A"]["raw"].y)
    np.testing.assert_array_equal(measured, old["samples"]["A"]["spectrum"].y)
    assert not np.array_equal(raw, measured)


def test_export_unwritable_or_interrupted_does_not_publish(demo, tmp_path, monkeypatch):
    from importlib import import_module
    module = import_module("ghostftir.export")
    job, base = demo
    result = run_job(job, base=base)
    before = set(tmp_path.iterdir())
    path = tmp_path / "final.csv"

    def interrupted(tmp, *args):
        tmp.write_text("partial")
        raise KeyboardInterrupt

    def denied(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(module, "_write", interrupted)
    with pytest.raises(KeyboardInterrupt):
        export(result, path, table="areas")
    assert set(tmp_path.iterdir()) == before
    monkeypatch.setattr(module.tempfile, "NamedTemporaryFile", denied)
    with pytest.raises(PermissionError):
        export(result, path, table="areas")
    assert set(tmp_path.iterdir()) == before
