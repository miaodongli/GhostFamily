"""Synthetic controls for multiscale detection; no instrument files required."""
import json

import numpy as np
import pytest

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.detection import detect
from ghostftir.peaks import select_peaks


def gaussian(x, center, width):
    return np.exp(-4 * np.log(2) * ((x - center) / width)**2)


def selected(rows):
    return [r for r in rows if r["selected"]]


@pytest.mark.parametrize("step", [.5, 1., 2.])
def test_mixed_scales_and_weak_band_under_local_noise(step):
    x = np.arange(400., 4000., step)
    noise = np.random.default_rng(118).normal(size=len(x)) * np.where(x < 2000, .001, .003)
    y = noise + gaussian(x, 720, 8) + .35 * gaussian(x, 731, 6)
    y += .015 * gaussian(x, 1500, 14) + .12 * gaussian(x, 3310, 340)
    s = Spectrum(x[::-1], y[::-1], meta={"resolution_cm1": 4})
    rows = detect(s)
    found = selected(rows)
    assert len(found) == 4
    assert found[0]["position"] == pytest.approx(3310, abs=30)
    assert [p["position"] for p in found[1:]] == pytest.approx([1500, 731, 720], abs=3)
    assert found[0]["width_cm1"] == pytest.approx(340, rel=.15)
    assert found[0]["local_noise"] > found[-1]["local_noise"]
    assert all(len(p["scales_cm1"]) >= 2 for p in found)
    assert all(p["height"] == y[p["index"]] and p["position"] == x[p["index"]] for p in rows)
    assert not selected(detect(Spectrum(x, noise)))
    json.dumps(rows, allow_nan=False)


def test_direct_measurements_and_scale_invariance_on_irregular_axis():
    x = np.arange(1000., 1400., .5)
    x[1::2] += .05
    y = .1 + .4 * np.maximum(0, 1 - abs(x - 1200) / 20)
    peak, = selected(detect(Spectrum(x, y, "normalized")))
    assert peak["interpolated_for_detection"] and peak["resolution_cm1"] is None
    assert peak["position"] == 1200 and peak["height"] == .5
    assert peak["prominence"] == pytest.approx(.4)
    assert peak["width_cm1"] == pytest.approx(20)
    assert peak["area_region"] == pytest.approx([1190., 1210.])
    assert peak["detection_area"] == pytest.approx(8.)
    assert "area" not in peak
    assert not selected(detect(Spectrum(x, y), min_width_cm1=21))
    assert not selected(detect(Spectrum(x, y), max_width_cm1=19))


def test_flagged_peaks_do_not_consume_a_slot_or_reappear_on_reselection():
    x = np.arange(500., 900.)
    y = gaussian(x, 502, 18) + gaussian(x, 690, 12)
    y[x == 750] = 10.
    rows = detect(Spectrum(x, y), limit=1, min_spacing=100)
    assert [p["position"] for p in selected(rows)] == [690]
    assert {p["reason"] for p in rows} == {"spike", "edge", None}
    assert selected(select_peaks(rows, prominence=0))[0]["position"] == 690
    assert not selected(detect(Spectrum(x, y), region=[600, 550]))


def test_baseline_artifact_and_real_weak_bands_with_a_tilt():
    x = np.arange(1000., 2000.)
    real = gaussian(x, 1500, 20) + .005 * gaussian(x, 1200, 110)
    raw = Spectrum(x, real + .0001 * x)
    corrected = Spectrum(x, real + .005 * gaussian(x, 1800, 110))
    rows = detect(corrected, before_baseline=raw)
    assert [p["position"] for p in selected(rows)] == [1500, 1200]
    assert rows[0]["reason"] == "baseline_artifact"
    with pytest.raises(AnalysisError):
        detect(corrected, before_baseline=Spectrum(x + 1, real))


def test_possible_shoulder_for_review_uses_a_measured_local_maximum():
    x = np.arange(1000., 1400., .5)
    y = gaussian(x, 1200, 50) + .2 * gaussian(x, 1220, 6)
    shoulder, strong = detect(Spectrum(x, y, meta={"resolution_cm1": 4}))
    assert strong["selected"] and not shoulder["selected"]
    assert shoulder["review"] == "possible_shoulder"
    i = shoulder["index"]
    assert y[i - 1] < y[i] > y[i + 1]


def test_flat_and_non_absorbance_curves():
    assert detect(Spectrum([0, 1, 2], [1, 1, 1])) == []
    valley, = detect(Spectrum([0, 1, 2], [1, .2, 1], "transmittance"))
    assert valley["selected"] and valley["method"] == "local_extrema"
    assert valley["height"] is None and "detection_area" not in valley


@pytest.mark.parametrize("options", [
    {"min_width_cm1": 4, "max_width_cm1": 2}, {"min_width_cm1": 0},
    {"noise_window_cm1": float("nan")}, {"min_snr": False}, {"min_snr": -1},
    {"prominence": -1}, {"limit": 0}, {"region": [0, 4]},
])
def test_invalid_options_even_without_maxima(options):
    with pytest.raises(AnalysisError):
        detect(Spectrum([0, 1, 2], [1, 1, 1]), **options)
