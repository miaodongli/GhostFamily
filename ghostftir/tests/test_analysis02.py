"""Verify application defaults and measurement provenance on synthetic signals."""
import json

import numpy as np
import pytest

from ghostftir import AnalysisError, Spectrum
from ghostftir.application import run_job
from ghostftir.export import records, export
from ghostftir.peaks import measure, compare_peaks, select_peaks
from ghostftir.processing import process


def _input(tmp_path):
    x = np.arange(500., 2101.)
    y = .01 + .00001 * x + .4 * np.exp(-.5 * ((x - 900.) / 9.)**2)
    y += .18 * np.exp(-.5 * ((x - 1600.) / 75.)**2)
    np.savetxt(tmp_path / "s.csv", np.column_stack([x, y]), delimiter=",",
               header="Wavenumber (cm^-1),Absorbance", comments="")
    return {"inputs": ["s.csv"]}


def test_default_measurement_is_reproducible_and_can_be_audited(tmp_path):
    job = _input(tmp_path)
    job["bands"] = [{"region": [1450, 1750]}]
    out = run_job(job, base=tmp_path)
    assert not out["errors"]
    r = out["samples"]["S1"]
    assert r["spectrum"].history[-1]["op"] == "baseline"
    assert r["diagnostics"][0]["method"] == "auto"
    band, = r["bands"]
    assert band["status"] == "ok" and band["peak_source"] == "detected"
    peak, = [p for p in r["peaks"] if p["id"] == band["id"]]
    assert peak["selected"] and peak["method"] == "multiscale"
    assert peak["height"] == band["height"]
    qc, = records(out, "baseline_qc")
    assert qc["auto_regions"] and "weights" not in qc and qc["converged"]
    assert qc["recipe"] == r["spectrum"].history[-1]["params"]["recipe"]
    json.dumps(list(records(out, "candidates")) + [qc], allow_nan=False)
    export(out, tmp_path / "qc.csv", table="baseline_qc")
    assert "auto_regions" in (tmp_path / "qc.csv").read_text()
    # A suppressed candidate must not reappear as a measured peak.
    job["peaks"] = {"prominence": 2}
    new = run_job(job, base=tmp_path)["samples"]["S1"]["bands"][0]
    assert new["reason"] == "peak_missing" and new["height"] is None
    assert new["area"] == band["area"]


def test_legacy_and_derivative_have_distinct_measurement_stages(tmp_path):
    job = _input(tmp_path)
    old = run_job(dict(job, steps=[{"op": "asls"}], peaks={"method": "legacy"}), base=tmp_path)
    assert not old["errors"]
    r = old["samples"]["S1"]
    assert r["spectrum"].history[-1]["op"] == "asls"
    assert "width_cm1" not in r["peaks"][0]
    job.update(steps=[{"op": "baseline"}, {"op": "derivative", "order": 2}],
               measure_stage=1, detect_stage=2, bands=[{"region": [830, 980]}])
    out = run_job(job, base=tmp_path)
    assert not out["errors"]
    r = out["samples"]["S1"]
    band, = r["bands"]
    assert band["peak_source"] == "measurement" and band["height"] > 0
    assert all(p["height"] is None for p in r["peaks"])
    assert any(p["id"] == band["id"] for p in records(out, "measurement_peaks"))


def test_local_windows_consistent_ratios_and_signed_area():
    x = np.arange(101.)
    y = .5 + x * .002
    for center, height in ((30, .4), (70, .2)):
        y += height * np.clip(1 - abs(x - center) / 10, 0., 1.)
    s = Spectrum(x, y)
    opts = dict(baseline_windows=[[42, 48], [12, 18]], reference=[60, 80],
                reference_windows=[[50, 57], [83, 99]])
    band = measure(s, [40, 20], **opts)
    assert band["baseline_windows"] == [[12, 18], [42, 48]]
    assert band["height"] == pytest.approx(.4)
    assert band["area"] == pytest.approx(4.)
    assert band["height_ratio"] == pytest.approx(2.)
    assert band["area_ratio"] == pytest.approx(2.)
    uncorrected = measure(s, [20, 40])
    assert compare_peaks([band], [uncorrected])[0]["delta_area"] is None
    for opts in (dict(baseline_windows=[[15, 25], [43, 49]]),
                 dict(baseline_windows=[[11, 12], [43, 49]]),
                 dict(reference_windows=[[11, 17], [43, 49]])):
        with pytest.raises(AnalysisError):
            measure(s, [20, 40], **opts)
    corrected = process(s, [{"op": "baseline", "method": "linear", "anchors": [0, 100]}])
    with pytest.raises(AnalysisError, match="局部基线"):
        measure(corrected.spectrum, [20, 40], baseline_windows=[[12, 18], [42, 48]])


def test_hard_filters_still_apply_when_reselecting():
    rows = [dict(index=1, position=100., intensity=.2, polarity="positive",
                 method="multiscale", prominence=.2, flags=["spike"])]
    row, = select_peaks(rows, prominence=0)
    assert not row["selected"] and row["reason"] == "spike"
