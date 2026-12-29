"""M6 numerical acceptance tests. Only closed-form synthetic spectra are used."""
import copy
import json
import math

import numpy as np
import pytest

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.fitting import fit_batch, fit_spectrum, normalize_config


def _gaussian(x, center, fwhm):
    sigma = fwhm / math.sqrt(8 * math.log(2))
    return np.exp(-0.5 * ((x - center) / sigma)**2)


def _spec(name="a", factor=1.0):
    x = np.arange(1550., 1661.)
    y = factor * (_gaussian(x, 1600, 12) + 0.5 * _gaussian(x, 1612, 12))
    return Spectrum(x, y, name=name)


def _fixed():
    return {"range": [1550, 1660], "peaks": [
        {"center": 1600, "fwhm": 12, "height": .9, "fixed": ["center", "fwhm"]},
        {"center": 1612, "fwhm": 12, "height": .4, "fixed": ["center", "fwhm"]},
    ]}


def _free():
    return {"range": [1660, 1550], "peaks": [
        {"center": 1599, "fwhm": 11, "height": .9,
         "bounds": {"center": [1597, 1603], "fwhm": [8, 16]}},
        {"center": 1613, "fwhm": 13, "height": .4,
         "bounds": {"center": [1609, 1615], "fwhm": [8, 16]}},
    ]}


def test_m61_gaussian_fixed_centers_widths_and_heights():
    config = _fixed()
    copy_config = copy.deepcopy(config)
    result = fit_spectrum(_spec(), config)
    assert config == copy_config
    assert result["status"] == "ok" and result["converged"]
    first, second = result["peaks"]
    assert (first["center"], second["center"]) == (1600, 1612)
    assert first["fwhm"] == second["fwhm"] == 12
    assert first["height"] == pytest.approx(1, rel=1e-6)
    assert second["height"] == pytest.approx(0.5, rel=1e-6)
    assert first["area"] == pytest.approx(12 * math.sqrt(math.pi / (4 * math.log(2))), rel=1e-6)
    assert first["area"] / second["area"] == pytest.approx(2, rel=1e-6)
    assert result["rmse"] < 1e-10
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_m62_free_fit_with_bad_initial_guesses_and_reversed_axis():
    s = _spec()
    result = fit_spectrum(Spectrum(s.x[::-1], s.y[::-1]), _free())
    assert result["range"] == [1550, 1660]
    assert result["status"] == "ok"
    for i, p in enumerate(result["peaks"]):
        assert p["center"] == pytest.approx(1600 + 12 * i, abs=0.01)
        assert p["fwhm"] == pytest.approx(12, abs=0.01)
        assert p["height"] == pytest.approx(1 - 0.5 * i, rel=0.001)
    np.testing.assert_allclose(np.sum(result["components"], axis=0), result["total"])
    np.testing.assert_allclose(s.y - result["total"], result["residual"])


def test_m63_three_distinct_areas_for_lorentzian():
    x = np.arange(95., 106.)
    y = 2 / (1 + ((x - 100) / 2)**2)
    config = {"range": [98, 102], "peaks": [
        {"center": 100, "height": 1.8, "fwhm": 4, "shape": "lorentzian", "fixed": ["center", "fwhm"]}
    ]}
    result = fit_spectrum(Spectrum(x, y), config)
    p = result["peaks"][0]
    assert result["status"] == "ok"
    assert p["area"] == pytest.approx(4 * math.pi)
    assert p["area_window"] == pytest.approx(2 * math.pi)
    assert result["integral"] == pytest.approx(6.2)
    config["range"] = [98.5, 101.5]
    result = fit_spectrum(Spectrum(x, y), config)
    assert result["integral"] == pytest.approx(5.05)
    assert result["x"] == [99, 100, 101]
    assert result["peaks"][0]["area_window"] == pytest.approx(8 * math.atan(0.75))


def test_m63_free_lorentzian_recovers_width_and_center():
    x = np.arange(90., 111.)
    y = 2 / (1 + ((x - 100) / 2)**2)
    config = {"range": [90, 110], "peaks": [
        {"center": 101, "height": 1.8, "fwhm": 5, "shape": "lorentzian"}
    ]}
    result = fit_spectrum(Spectrum(x, y), config)
    p = result["peaks"][0]
    assert p["center"] == pytest.approx(100)
    assert p["height"] == pytest.approx(2)
    assert p["fwhm"] == pytest.approx(4)


def test_m64_identical_components_are_underdetermined_despite_small_residual():
    config = _fixed()
    config["peaks"][1]["center"] = 1600
    s = _spec()
    s = Spectrum(s.x, 1.5 * _gaussian(s.x, 1600, 12))
    result = fit_spectrum(s, config)
    assert result["converged"] and result["rmse"] < 1e-9
    assert result["status"] == "review"
    assert "fit_unresolved" in result["issues"]
    assert result["integral"] > 0
    for p in result["peaks"]:
        assert p["area"] is None and p["area_window"] is None


def test_m64_hit_bound():
    config = _fixed()
    config["peaks"][0]["bounds"] = {"height": [0, 0.95]}
    result = fit_spectrum(_spec(), config)
    assert "fit_bound_active" in result["issues"]
    assert result["peaks"][0]["at_bounds"] == ["height"]
    assert result["peaks"][0]["height"] == pytest.approx(.95)
    assert result["peaks"][0]["area"] is None


def test_fully_fixed_is_model_evaluation_and_constant_inputs_are_flagged():
    s = _spec()
    cfg = _fixed()
    for peak in cfg["peaks"]:
        peak["fixed"].append("height")
    result = fit_spectrum(s, cfg)
    assert result["converged"] is None
    assert result["n_free"] == result["nfev"] == 0
    assert "fit_all_fixed" in result["issues"]
    result = fit_spectrum(Spectrum(s.x, np.zeros_like(s.y)), _fixed())
    assert result["status"] == "review" and "fit_no_signal" in result["issues"]
    assert result["peaks"][0]["area"] is None


def test_m64_too_few_samples_nonconvergence_and_low_resolution():
    with pytest.raises(AnalysisError, match="采样点不足"):
        fit_spectrum(Spectrum([1550, 1660], [0, 1]), _fixed())
    result = fit_spectrum(_spec(), {**_free(), "max_nfev": 1})
    assert result["status"] == "review" and not result["converged"]
    assert "fit_not_converged" in result["issues"]
    assert result["peaks"][0]["area"] is None
    config = _fixed()
    config["peaks"][1]["fwhm"] = .3
    result = fit_spectrum(_spec(), config)
    assert "fit_undersampled" in result["issues"]


@pytest.mark.parametrize("key,value", [
    ("bounds", {"center": [1601, 1599]}), ("bounds", {"center": [1601, 1603]}),
    ("bounds", {"fwhm": [0, 10]}), ("bounds", {"height": [1, 1]}),
    ("bounds", {"other": [1, 2]}), ("center", 1700), ("fwhm", 0), ("height", -1),
    ("height", float("nan")), ("center", float("inf")), ("height", False),
    ("shape", "whatever"), ("fixed", ["height", "height"]), ("fixed", "center"),
    ("fixed", ["x"]), ("id", "p2"), ("id", "=1+1"), ("missing", 1),
])
def test_m64_invalid_template_is_rejected_before_fit(key, value):
    config = _fixed()
    config["peaks"][0][key] = value
    with pytest.raises(AnalysisError):
        normalize_config(config)


@pytest.mark.parametrize("config", [
    {}, {"range": [1, 2], "peaks": []}, {**_fixed(), "max_nfev": 0},
    {**_fixed(), "range": [1600, 1600]}, {**_fixed(), "peaks": [{}]},
    {**_fixed(), "typo": None},
])
def test_m64_invalid_config(config):
    with pytest.raises(AnalysisError):
        fit_spectrum(_spec(), config)


def test_m65_independent_batch_is_order_and_failure_invariant():
    a, b, c = _spec(), Spectrum([1550, 1600, 1620], [0, 1, 0], name="b"), _spec("c", 1.6)
    cfg = _free()
    results = fit_batch([a, b, c], cfg)
    assert results[0] == fit_spectrum(a, cfg)
    assert results[1]["status"] == "failed" and results[1]["code"] == "fit_coverage"
    assert results[2] == fit_spectrum(c, cfg)
    assert results[2]["peaks"][0]["height"] == pytest.approx(1.6)
    assert fit_batch([c, b, a], cfg) == results[::-1]
    results[0]["config"]["peaks"][0]["center"] = -1
    assert results[2]["config"]["peaks"][0]["center"] == 1599
    assert cfg["peaks"][0]["center"] == 1599


@pytest.mark.parametrize("kind", ["unknown", "percent", "transmittance", "derivative1"])
def test_reject_wrong_kind_without_attempting_conversion(kind):
    s = _spec()
    with pytest.raises(AnalysisError, match="吸光度"):
        fit_spectrum(Spectrum(s.x, s.y, kind=kind), _free())
