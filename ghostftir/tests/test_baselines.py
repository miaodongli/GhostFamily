"""合成曲线的数值参照、永久保护与可追溯性。"""
import json

import numpy as np
import pytest

from ghostftir.baselines import baseline
from ghostftir.core import AnalysisError, Spectrum


def _bands(step=1., center=3330.):
    x = np.arange(500., 4000.01, step)
    background = .12 + .00004 * x
    broad = .13 * np.exp(-.5 * ((x - center) / 130.) ** 2)
    narrow = .24 * np.exp(-.5 * ((x - (center - 430.)) / 9.) ** 2)
    return Spectrum(x, background + broad + narrow)


@pytest.mark.parametrize("center", [3330., 1730.])
def test_auto_follows_band_location_and_preserves_neighbor(center):
    s = _bands(center=center)
    result = baseline(s)
    diag = result.diagnostics
    assert diag["method"] == "auto" and diag["converged"]
    assert any(a < center < b for a, b in diag["auto_regions"])
    assert diag["auto_evidence"][0]["width_cm"] > 200.
    assert abs(np.interp(center, s.x, result.spectrum.y) - .13) < .01
    assert abs(np.interp(center - 430, s.x, result.spectrum.y) - .24) < .01
    assert baseline(s, method="asls").spectrum.y[s.x == center].item() < .06
    json.dumps(diag, allow_nan=False)


def test_different_detected_locations_share_recipe_and_background_is_separate():
    a, b = (baseline(_bands(center=center)) for center in (1730, 3330))
    assert a.spectrum.history == b.spectrum.history
    assert a.diagnostics["protected_regions"] != b.diagnostics["protected_regions"]
    assert a.spectrum.history[-1]["op"] == "baseline"
    assert a.baseline.history[-1]["op"] == "background"
    assert not a.spectrum.y.flags.writeable
    assert a.spectrum.kind == a.baseline.kind == "absorbance"
    np.testing.assert_allclose(a.spectrum.y + a.baseline.y, _bands(center=1730).y)


@pytest.mark.parametrize("step", [.25, .5, 1., 2.])
def test_physical_penalty_and_density_consistency(step):
    s = _bands(step)
    result = baseline(s)
    assert result.diagnostics["effective_lam"] == pytest.approx(1e6 / step**4)
    reference = baseline(_bands())
    np.testing.assert_allclose(np.interp(reference.spectrum.x, s.x, result.baseline.y),
                               reference.baseline.y, atol=.002, rtol=0)


@pytest.mark.parametrize("method", ["auto", "asls", "rubberband", "pchip", "linear"])
def test_mask_is_permanent_including_candidate_search(method):
    x = np.arange(601.)
    y = .05 + .01 * np.cos(x / 170.) + .04 * np.exp(-((x - 105.) / 6.) ** 2)
    altered = y.copy()
    altered[220:401] -= 1e5
    args = {"method": method, "protect": [[400, 270], [220, 290]]}
    if method in ("linear", "pchip"):
        args["anchors"] = [600, 219.5, 0]
    first, second = [baseline(Spectrum(x, vals), **args) for vals in (y, altered)]
    np.testing.assert_array_equal(first.baseline.y, second.baseline.y)
    assert first.spectrum.history[-1]["params"]["recipe"]["protect"] == [[220., 400.]]
    if method in ("auto", "asls"):
        assert second.diagnostics["converged"]
        assert np.all(np.asarray(second.diagnostics["weights"])[220:401] == 0)


@pytest.mark.parametrize("n", [3, 4, 22])
def test_final_weights_satisfy_independent_dense_system(n):
    x = np.arange(n) * 2.
    s = Spectrum(x, .1 + np.cos(.3 * x))
    args = {"protect": [[4., 8.]]} if n > 8 else {}
    r = baseline(s, method="asls", lam=100, p=.1, **args)
    w = np.diag(r.diagnostics["weights"])
    difference = np.diff(np.eye(n), n=2, axis=0)
    ref = np.linalg.solve(w + 100 / 2**4 * difference.T @ difference, w @ s.y)
    np.testing.assert_allclose(r.baseline.y, ref, atol=1e-11, rtol=0)


def test_iteration_exhaustion_rejects_the_result():
    with pytest.raises(AnalysisError) as caught:
        baseline(_bands(), max_iter=1)
    assert caught.value.code == "baseline_not_converged"
    d = caught.value.diagnostics
    assert not d["converged"] and d["iterations"] == 1
    assert d["final_tolerance"] > d["recipe"]["tol"]


def test_manual_interpolation_accepts_irregular_coordinates_and_off_grid_anchors():
    s = Spectrum([7, 5, 3, 1, 0], [0, 1, 2, 1, 0])
    line = baseline(s, method="linear", anchors=[7, 0])
    np.testing.assert_array_equal(line.baseline.y, 0)
    multi = baseline(s, method="linear", anchors=[7, 2, 0])
    assert multi.diagnostics["anchor_points"] == [[0., 0.], [2., 1.5], [7., 0.]]
    np.testing.assert_allclose(multi.baseline.y, [0., .75, 1.2, .6, 0.])
    with pytest.raises(AnalysisError) as caught:
        baseline(s)
    assert caught.value.code == "irregular_spacing"


def test_pchip_preserves_monotone_segments_and_warns_about_extrapolation():
    x = np.arange(9.)
    s = Spectrum(x, [1, 0, 1, 1, 2, 1, 1, 0, 1])
    r = baseline(s, method="pchip", anchors=[1, 4, 7])
    # 三个等距对称点下 PCHIP 两端割线加权导数与这条抛物线相同。
    np.testing.assert_allclose(r.baseline.y[1:-1], 2 - 2 * ((x[1:-1] - 4) / 3)**2, atol=1e-12)
    assert "baseline_anchor_extrapolation" in r.diagnostics["warnings"]
    np.testing.assert_allclose(r.baseline.y[[0, -1]], [-2/3, -2/3])


def test_lower_hull_and_signed_residual_quality():
    s = Spectrum([0, 1, 3, 6, 7], [1, 3, -2, 8, 2])
    hull = baseline(s, method="rubberband")
    assert hull.diagnostics["anchor_points"] == [[0, 1], [3, -2], [7, 2]]
    np.testing.assert_allclose(hull.baseline.y, [1, 0, -2, 1, 2])
    line = baseline(s, method="linear", anchors=[0, 7])
    assert line.spectrum.y[2] < 0 and line.diagnostics["quality"]["negative_fraction"] == .2
    assert "baseline_negative_residual" in line.diagnostics["warnings"]


@pytest.mark.parametrize("options,code", [
    ({"method": "x"}, "invalid_baseline_method"),
    ({"protect": [3000, 3500]}, "invalid_region"),
    ({"protect": [[500, 700]]}, "unbounded_protection"),
    ({"protect": [[510.2, 510.3]]}, "empty_protection"),
    ({"method": "linear"}, "anchors_required"),
    ({"method": "pchip", "anchors": [600, 600]}, "invalid_anchors"),
    ({"method": "linear", "anchors": [600, 700], "protect": [[610, 710]]}, "protected_anchor"),
    ({"method": "rubberband", "anchors": [600, 700]}, "invalid_anchors"),
    ({"method": "rubberband", "p": .1}, "invalid_baseline_parameters"),
    ({"p": 1}, "invalid_baseline_parameters"),
    ({"lam": 0}, "invalid_baseline_parameters"),
    ({"tol": 0}, "invalid_baseline_parameters"),
])
def test_reject_unsupported_combinations(options, code):
    with pytest.raises(AnalysisError) as caught:
        baseline(_bands(), **options)
    assert caught.value.code == code


def test_straight_line_is_stable_and_requires_absorbance():
    x = np.arange(501.)
    y = 10. + x * .21
    r = baseline(Spectrum(x, y))
    np.testing.assert_allclose(r.spectrum.y, 0, atol=1e-12)
    assert r.diagnostics["auto_regions"] == []
    with pytest.raises(AnalysisError) as caught:
        baseline(Spectrum(x, y, "percent"))
    assert caught.value.code == "absorbance_required"


def test_auto_replaces_overshoot_only_inside_the_gap():
    x = np.arange(500., 4001.)
    y = .02 + .4*np.exp(-.5*((x - 1800)/25)**2) + .05*np.exp(-.5*((x - 2300)/125)**2)
    s = Spectrum(x, y)
    result = baseline(s)
    details = result.diagnostics
    assert "baseline_overshoot_bridged" in details["warnings"]
    bridge, = details["bridges"]
    a, b = bridge["region"]
    assert a < 2300 < b and bridge["excursion"] > bridge["threshold"]
    internal = (a < x) & (x < b)
    raw_fit = baseline(s, method="asls", protect=details["protected_regions"]).baseline.y
    assert raw_fit[internal].min() < min(np.interp([a, b], x, raw_fit)) - .01
    np.testing.assert_array_equal(result.baseline.y[~internal], raw_fit[~internal])
    np.testing.assert_allclose(result.baseline.y[internal],
                               np.interp(x[internal], [a, b], np.interp([a, b], x, raw_fit)))


def test_auto_skips_edge_band_with_insufficient_support():
    x = np.arange(400., 4001.)
    noise = np.random.default_rng(44).normal(0, .0001, size=len(x))
    s = Spectrum(x, .2 + np.exp(-.5 * ((x - 530) / 85)**2) + noise)
    diag = baseline(s).diagnostics
    assert diag["auto_regions"] == []
    assert "baseline_edge_band" in diag["warnings"]

