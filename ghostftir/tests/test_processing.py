"""M2/M4 独立构造数学期望值。所有输入均为测试内合成。"""
import json
import numpy as np
import pytest

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.processing import (
    asls, derivative, normalize, process, resample, smooth, to_absorbance,
)


@pytest.fixture
def polynomial():
    t = np.arange(-8., 9., 2.)
    return Spectrum(t + 1600, 1 + .02 * t + .001 * t**2)


@pytest.mark.parametrize("kind,y", [
    ("absorbance", [0, 1, 2]), ("transmittance", [1, .1, .01]), ("percent", [100, 10, 1]),
])
def test_absorbance_formula(kind, y):
    original = Spectrum([600, 601, 602], y, kind)
    result = process(original, [{"op": "absorbance"}])
    np.testing.assert_allclose(result.spectrum.y, [0, 1, 2], atol=1e-12, rtol=0)
    np.testing.assert_array_equal(original.y, y)
    assert not original.history and not result.warnings
    assert result.spectrum.kind == "absorbance"


def test_above_hundred_percent_not_clipped():
    s = Spectrum([600, 620, 650], [104, 100, 55], "percent")
    p = process(s, [{"op": "absorbance"}])
    assert p.warnings == ["transmittance_out_of_range"]
    assert p.spectrum.y[0] == pytest.approx(-np.log10(1.04), abs=1e-12)
    assert s.y[0] == 104


@pytest.mark.parametrize("bad", [0, -1])
def test_illegal_transmittance_blocks(bad):
    with pytest.raises(AnalysisError) as e:
        to_absorbance(Spectrum([1, 2, 3], [1, bad, 1], "transmittance"))
    assert e.value.code == "nonpositive_transmittance"


def test_unknown_preserves_raw_only():
    original = Spectrum([1, 2, 3], [0, 1, 0], "unknown")
    assert process(original, []).spectrum is original
    with pytest.raises(AnalysisError) as e:
        process(original, [{"op": "absorbance"}])
    assert e.value.code == "intensity_kind_required"
    assert e.value.partial.spectrum is original


def test_asls_independent_normal_equation():
    s = Spectrum([1, 2, 3, 4, 5], [7, 0, 23, 0, 7])
    v = np.array([4., 4., 5., 4., 4.])
    weights = np.array([.25, .75, .25, .75, .25])
    d = np.diff(np.eye(5), n=2, axis=0)
    np.testing.assert_array_equal(weights * (s.y - v), .75 * d.T @ d @ v)
    result = asls(s, lam=.75, p=.25)
    np.testing.assert_allclose(result.baseline.y, v, atol=1e-9, rtol=0)
    np.testing.assert_allclose(result.spectrum.y, s.y - v, atol=1e-9, rtol=0)
    assert result.diagnostics["weights"] == weights.tolist()
    assert result.diagnostics["converged"] is True
    json.dumps(result.diagnostics, allow_nan=False)


def test_default_asls_matches_locked_adapter_reference():
    import pybaselines
    from pybaselines.whittaker import asls as oracle

    x = np.arange(600., 2201.)
    y = .2 + x * .0001 + np.exp(-.5 * ((x - 1600) / 25)**2)
    actual = asls(Spectrum(x, y))
    expected, info = oracle(y, x_data=x, lam=1e6, p=.01, diff_order=2, max_iter=50, tol=.001)
    assert actual.diagnostics["pybaselines"] == pybaselines.__version__ == "1.2.1"
    np.testing.assert_allclose(actual.baseline.y, expected, atol=1e-10, rtol=0)
    np.testing.assert_allclose(actual.spectrum.y, y - expected, atol=1e-10, rtol=0)
    np.testing.assert_allclose(actual.diagnostics["tol_history"], info["tol_history"], rtol=0, atol=1e-12)
    assert actual.diagnostics["converged"] == (info["tol_history"][-1] <= .001)


def test_asls_failure_keeps_preceding_versions():
    x = np.arange(200.)
    s = Spectrum(x, np.exp(-.5 * ((x - 50) / 18)**2))
    with pytest.raises(AnalysisError) as e:
        process(s, [{"op": "absorbance"}, {"op": "asls", "max_iter": 1}, {"op": "smooth"}])
    err = e.value
    assert err.code == "baseline_not_converged"
    assert err.step_index == 1 and not err.diagnostics["converged"]
    assert len(err.partial.stages) == 1 and not err.partial.baselines
    np.testing.assert_array_equal(err.partial.spectrum.y, s.y)
    assert not s.history


@pytest.mark.parametrize("operation", [asls, smooth, derivative])
def test_irregular_spacing_requires_explicit_interpolation(operation):
    s = Spectrum([1., 2., 4., 6., 9.], [0., 0., 2., 0., 0.])
    with pytest.raises(AnalysisError) as e:
        operation(s)
    assert e.value.code == "irregular_spacing"
    new = resample(s, step=1)
    np.testing.assert_array_equal(new.x, np.arange(1, 10))
    np.testing.assert_array_equal(new.y, [0, 0, 1, 2, 1, 0, 0, 0, 0])
    np.testing.assert_array_equal(s.x, [1., 2., 4., 6., 9.])
    assert new.history[-1]["params"]["method"] == "linear"
    assert new.history[-1]["params"]["actual_region"] == [1., 9.]
    operation(new)


def test_no_extrapolation_or_short_tail(polynomial):
    with pytest.raises(AnalysisError) as e:
        resample(polynomial, step=1, region=[1591, 1601])
    assert e.value.code == "region_out_of_range"
    sampled = resample(polynomial, step=3, region=[1608., 1592.])
    np.testing.assert_array_equal(sampled.x, [1592, 1595, 1598, 1601, 1604, 1607])
    with pytest.raises(AnalysisError):
        resample(polynomial, step=1e-8)


@pytest.mark.parametrize("reverse", [False, True])
def test_sg_quadratic_physical_derivatives(polynomial, reverse):
    t = polynomial.x - 1600
    s = Spectrum(polynomial.x[::-1], polynomial.y[::-1]) if reverse else polynomial
    for result, expected in [(smooth(s), polynomial.y), (derivative(s), .02 + .002 * t),
                             (derivative(s, order=2), np.full(t.size, .002))]:
        np.testing.assert_allclose(result.y, expected, rtol=0, atol=1e-10)
        assert result.history[-1]["params"]["mode"] == "interp"
        assert result.history[-1]["params"]["step"] == 2


@pytest.mark.parametrize("step", [
    {"op": "smooth", "window": 15}, {"op": "smooth", "window": 4},
    {"op": "smooth", "polyorder": 5}, {"op": "derivative", "order": 2, "polyorder": 1},
    {"op": "smooth", "unknown_field": 5}, {"op": "resample"},
    {"op": "asls", "lam": float("nan")}, {"op": "asls", "p": 0}, {"op": "asls", "tol": -1},
    {"op": "asls", "max_iter": False}, {"op": "derivative", "order": 3}, {"op": "missing"},
])
def test_malformed_operations_fail_closed(polynomial, step):
    with pytest.raises(AnalysisError) as err:
        process(polynomial, [step])
    assert err.value.step_index == 0 and not err.value.partial.stages


def test_step_order_and_immutability():
    from scipy.signal import savgol_filter

    x = np.arange(11.) * 2
    s = Spectrum(x, np.sin(x))
    start = [{"op": "smooth", "window": 7}, {"op": "derivative"}]
    a, b = process(s, start), process(s, start[::-1])
    for result, order in [(a, start), (b, start[::-1])]:
        y = s.y
        assert [h["op"] for h in result.spectrum.history] == [op["op"] for op in order]
        for stage, option in zip(result.stages, order, strict=True):
            degree = int(option["op"] == "derivative")
            y = savgol_filter(y, option.get("window", 5), 2, deriv=degree, delta=2, mode="interp")
            np.testing.assert_allclose(stage.y, y, atol=1e-12, rtol=0)
        json.dumps(result.spectrum.history, allow_nan=False)
    assert a.spectrum.history != b.spectrum.history
    np.testing.assert_array_equal(s.y, np.sin(x))


@pytest.mark.parametrize("method,divisor", [("minmax", 4), ("l2", 5), ("area", 10)])
def test_norm(method, divisor):
    s = Spectrum([1, 3, 5], [0, 3, 4])
    normalized = normalize(s, method=method)
    np.testing.assert_allclose(normalized.y, s.y / divisor, atol=1e-10, rtol=0)
    assert normalized.kind == "normalized"
    assert normalized.history[-1]["params"]["divisor"] == pytest.approx(divisor)


def test_normalization_by_reference_and_area():
    s = Spectrum([1, 2, 3, 4, 5], [0, 3, 0, 5, 0])
    ref = normalize(s, method="reference", region=[1, 3])
    area = normalize(s, method="area", region=[5, 3])
    np.testing.assert_allclose(ref.y, s.y / 3, atol=1e-10, rtol=0)
    np.testing.assert_allclose(area.y, s.y / 5, atol=1e-10, rtol=0)
    for kwargs in ({}, {"region": [1, 2]}, {"region": [1, 5]},
                   {"region": [1, 3], "min_reference": 3}):
        with pytest.raises(AnalysisError):
            normalize(s, method="reference", **kwargs)


@pytest.mark.parametrize("method", ["minmax", "l2", "area"])
def test_zero_normalization_undefined(method):
    with pytest.raises(AnalysisError) as err:
        normalize(Spectrum([1, 2, 3], [0, 0, 0]), method=method)
    assert err.value.code == "invalid_normalization_divisor"


def test_resampling_a_linear_ramp_does_not_guarantee_asls_convergence():
    """直线的权重可能在数值误差下反复变化，禁止把网格可用等同于基线收敛。"""
    from pybaselines.whittaker import asls as oracle

    s = Spectrum([1., 2., 4., 6., 9.], [1., 3., 7., 11., 17.])
    new = resample(s, step=1)
    np.testing.assert_array_equal(new.y, 2 * new.x - 1)
    baseline, diagnostics = oracle(new.y, x_data=new.x, lam=1e6, p=.01, diff_order=2,
                                   max_iter=50, tol=.001)
    if diagnostics["tol_history"][-1] <= .001:
        np.testing.assert_allclose(asls(new).baseline.y, baseline, rtol=0, atol=1e-10)
    else:
        with pytest.raises(AnalysisError) as e:
            asls(new)
        assert e.value.code == "baseline_not_converged"

def test_sg_ill_conditioned_high_order_must_preserve_constants_or_refuse():
    """旧 SciPy 实现可能返回全零附近的系数，升级后若正确复现也可通过。"""
    s = Spectrum(np.arange(151), np.ones(151))
    try:
        output = smooth(s, window=101, polyorder=12)
    except AnalysisError as err:
        assert err.code in {"sg_unstable", "sg_failed"}
    else:
        np.testing.assert_allclose(output.y, 1., rtol=0, atol=1e-6)


def test_sg_refuses_unbounded_allocation():
    s = Spectrum(np.arange(1001), np.ones(1001))
    with pytest.raises(AnalysisError) as err:
        smooth(s, window=1001, polyorder=500)
    assert err.value.code == "sg_size_limit"
