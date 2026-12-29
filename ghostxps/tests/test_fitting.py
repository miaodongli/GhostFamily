"""Independent line-shape, background, constraints and diagnostics checks."""

import json
from math import inf

import numpy as np
import pytest
from scipy.integrate import quad
from scipy.optimize import brentq

from ghostxps.fitting import baseline, fit
from ghostxps.model import XPSError

X = np.linspace(-10, 10, 1001)
P = {"id": "A", "shape": "gaussian", "center": 0.0, "height": 20.0, "fwhm": 2.0}


def calc(peaks, signal=None, **kw):
    return fit(
        X, np.zeros_like(X) if signal is None else signal, region=[10, -10], peaks=peaks, **kw
    )


def formula(x, shape, mix, center=0.0, width=2.0, height=20.0):
    """Direct expression with a separately solved half-height position."""
    u = (x - center) / width
    m = mix / 100
    g = 2.0 ** (-4 * u**2)
    l = 1 / (1 + 4 * u**2)
    if shape == "gaussian":
        return height * g
    if shape == "lorentzian":
        return height * l
    if shape == "gl_sum":
        return height * (g * (1 - m) + m * l)

    def raw(z):
        return 2.0 ** (-4 * (1 - m) * z**2) / (1 + 4 * m * z**2)

    half = brentq(lambda t: raw(t) - 0.5, 0.2, 0.8)
    return height * raw(2 * half * u)


@pytest.mark.parametrize(
    "shape,mix",
    [
        ("gaussian", None),
        ("lorentzian", None),
        *((s, m) for s in ["gl_sum", "gl_product"] for m in (0, 30, 70, 100)),
    ],
)
def test_analytical_shapes(shape, mix):
    peak = dict(P, shape=shape)
    if mix is not None:
        peak["mix"] = mix
    out = calc([peak], np.full(X.shape, 12.0))
    expected = formula(X, shape, mix or 0.0)
    c = out["components"]["A"]
    assert out["status"] == "fixed" and out["optimizer"] is None
    assert c[500] == pytest.approx(20)
    assert c[450] == pytest.approx(10)
    assert c[550] == pytest.approx(10)
    np.testing.assert_allclose(c, expected, atol=1e-10)
    np.testing.assert_allclose(out["envelope"], 12 + c)
    np.testing.assert_allclose(out["residual"], -c, atol=1e-14)
    row = out["peaks"][0]
    full, _ = quad(lambda e: formula(e, shape, mix or 0.0), -inf, inf)
    assert row["area"] == pytest.approx(full, rel=1e-10)
    assert row["area_window"] == pytest.approx(0.02 * (c.sum() - 0.5 * (c[0] + c[-1])))
    assert row.get("mix") == mix


def test_linear_irregular_grid_and_window():
    x = np.array([8, 7.9, 5, 4.4, 1])
    y = np.array([10, 8, 100, 4, 2])
    expected = 3 + (x - 1) * 6 / 7
    np.testing.assert_allclose(baseline(x, y, window=2), expected)
    np.testing.assert_allclose(baseline(x[::-1], y[::-1], window=2), expected[::-1])


def test_shirley_known_solution_nonuniform_and_axis():
    # Construct a stepped background from an independently integrated net peak.
    x = np.linspace(0, 1, 401) ** 1.3
    net = 12 * np.sin(np.pi * x) ** 4
    integ = np.r_[0, np.cumsum((net[1:] + net[:-1]) * np.diff(x) / 2)]
    expected = 2 + 3 * integ / integ[-1]
    y = expected + net
    np.testing.assert_allclose(baseline(x, y, "shirley"), expected, atol=2e-8, rtol=0)
    np.testing.assert_allclose(baseline(x[::-1], y[::-1], "shirley"), expected[::-1], atol=2e-8)
    np.testing.assert_allclose(baseline(100 - x, y, "shirley", axis="KE"), expected, atol=2e-8)
    out = fit(x, y, region=[0, 1], peaks=[dict(P, center=0.4)], background="shirley")
    assert out["status"] == "fixed"
    assert out["background_info"]["iterations"] > 1
    with pytest.raises(XPSError, match="迭代上限"):
        baseline(x, y, "shirley", max_iter=1, tol=1e-15)


@pytest.mark.parametrize(
    "x,y,options",
    [
        ([1, 1], [1, 2], {}),
        ([1, 3, 2], [2, 2, 2], {}),
        ([1, 2, 3], [1, 2], {}),
        ([1, 2, 3], [1, np.nan, 2], {}),
        ([1, 2, 3], [1, 2, 3], {"window": 2}),
        ([1, 2, 3], [3, 4, 2], {"method": "shirley"}),
        ([1, 2, 3], [1, 2, 3], {"method": "shirley"}),
        ([1, 2, 3], [1, 2, 3], {"method": "smart"}),
    ],
)
def test_background_rejects_bad_data(x, y, options):
    with pytest.raises(XPSError):
        baseline(x, y, **options)


@pytest.mark.parametrize("shape", ["gl_product", "gl_sum"])
@pytest.mark.parametrize("true_mix", [30, 70])
def test_mix_fixed_then_fit(shape, true_mix):
    signal = formula(X, shape, true_mix)
    # Pin the independently generated terminal values to exact background.
    signal[[0, -1]] = 0
    p = dict(P, shape=shape, mix=53.0, fixed=["center", "height", "fwhm"])
    old = calc([p], signal)
    out = calc([p], signal, mode="optimize")
    assert old["peaks"][0]["mix"] == p["mix"] == 53.0
    assert out["peaks"][0]["mix"] == pytest.approx(true_mix, abs=0.05)
    assert out["peaks"][0]["initial"]["mix"] == 53.0
    assert out["optimizer"]["free"] == ["A.mix"]
    p["fixed"] = ["center", "mix", "fwhm"]
    assert calc([p], signal, mode="optimize")["peaks"][0]["mix"] == 53.0


def test_doublet_links_bounds_and_fraction():
    a = dict(P, center=-2.0, group="G1", bounds={"center": [-3.0, 1.0]})
    b = {
        "id": "B",
        "shape": "lorentzian",
        "group": "G2",
        "links": {
            "center": {"to": "A", "offset": 4.0},
            "fwhm": {"to": "A"},
            "area": {"to": "A", "ratio": 0.5},
        },
        "bounds": {"center": [1.5, 2.5]},
    }
    signal = formula(X, "gaussian", 0, center=-2.1, height=20.0, width=1.5) + formula(
        X, "lorentzian", 100, center=1.9, height=10.0 / np.sqrt(np.pi * np.log(2)), width=1.5
    )
    signal[[0, -1]] = 0
    out = calc([b, a], signal, mode="optimize")
    assert out["status"] == "converged"
    qb, qa = out["peaks"]
    assert qa["center"] == pytest.approx(-2.1, abs=0.001)
    assert qa["fwhm"] == pytest.approx(1.5, abs=0.001)
    assert qa["fwhm"] == qb["fwhm"]
    assert qa["center"] + 4 == qb["center"]
    assert qa["area"] == pytest.approx(2 * qb["area"])
    assert out["group_fractions"] == pytest.approx({"G1": 2 / 3, "G2": 1 / 3})
    assert qa["fraction"] == pytest.approx(2 / 3)
    assert a["center"] == -2.0
    assert not b.get("height")
    json.dumps(out["peaks"], allow_nan=False)
    reversed_fit = fit(X[::-1], signal[::-1], region=[-10, 10], peaks=[a, b], mode="optimize")
    assert reversed_fit["peaks"][0]["center"] == pytest.approx(qa["center"], abs=1e-7)
    np.testing.assert_allclose(out["envelope"], reversed_fit["envelope"][::-1], atol=1e-6)


def test_chain_area_dynamic_height():
    a = dict(P, shape="lorentzian")
    b = {
        "id": "B",
        "center": -2.0,
        "shape": "gl_sum",
        "mix": 20,
        "fwhm": 3.0,
        "links": {"area": {"to": "A", "ratio": 2}},
    }
    c = {
        "id": "C",
        "center": 3.0,
        "shape": "gaussian",
        "fwhm": 2.0,
        "links": {"area": {"to": "B", "ratio": 3}},
    }
    rc, rb, ra = calc([c, b, a])["peaks"]
    assert rc["area"] == pytest.approx(6 * ra["area"])
    assert rb["height"] != 2 * ra["height"]


@pytest.mark.parametrize(
    "patch",
    [
        {"mix": 30},
        {"shape": "gl_sum"},
        {"shape": "gl_product", "mix": 104},
        {"shape": "gl_sum", "mix": -1},
        {"shape": "voigt"},
        {"id": ""},
        {"height": -1},
        {"fwhm": 0},
        {"center": np.nan},
        {"center": True},
        {"center": 11},
        {"fixed": ["mix"]},
        {"fixed": "center"},
        {"bounds": {"fwhm": [3, 4]}},
        {"bounds": {"center": [1, -1]}},
        {"links": {"height": {"to": "MISSING"}}},
        {"links": {"height": {"to": "A"}}},
        {"links": {"area": {"to": "A"}}},
        {"links": {"offset": 1}},
        {"offset": 3},
    ],
)
def test_invalid_constraints(patch):
    with pytest.raises(XPSError):
        calc([{**P, **patch}])


def test_conflict_and_cycle_detection():
    p = dict(P, id="B", links={"area": {"to": "A"}})
    for ps in (
        [P, P],
        [dict(P, links={"area": {"to": "B"}}), p],
        [dict(P, links={"height": {"to": "B"}}), p],
        [P, dict(p, height=1)],
        [P, dict(p, fixed=["height"])],
        [P, dict(p, bounds={"height": [1, 50]})],
    ):
        with pytest.raises(XPSError):
            calc(ps)
    with pytest.raises(XPSError):
        calc([dict(P, fixed=["height", "center", "fwhm"])], mode="optimize")


def test_diagnostic_states():
    g = dict(P, group="I")
    b = dict(P, id="B")
    out = calc([g, b], mode="optimize", max_nfev=1)
    assert out["status"] == "not_converged"
    assert not out["optimizer"]["converged"]
    assert out["group_fractions"] == {}
    assert any("overlap" in w for w in out["warnings"])
    assert any("incomplete_groups" in w for w in out["warnings"])
    assert any("ill_conditioned" in w for w in out["warnings"])
    out = calc([dict(g, height=0.0)])
    assert out["group_fractions"] == {}
    assert out["peaks"][0]["fraction"] is None
    noise = np.random.default_rng(1073).normal(size=X.size)
    out = calc([dict(P, height=0.1, mix=57, shape="gl_product")], noise)
    assert any("weak_signal" in w for w in out["warnings"])
    out = calc([dict(P, bounds={"height": [1, 21]})], mode="optimize")
    assert any("bound" in w for w in out["warnings"])


def test_existing_results_are_independent_of_future_parameter_edits():
    a = dict(P, bounds={"center": [-1, 1]}, fixed=["center"])
    b = dict(P, id="B", links={"fwhm": {"to": "A"}})
    frozen = calc([a, b])
    a["bounds"]["center"][0] = -0.3
    a["fixed"].clear()
    b["links"]["fwhm"]["ratio"] = 2
    assert frozen["peaks"][0]["bounds"]["center"] == [-1, 1]
    assert frozen["peaks"][0]["fixed"] == ["center"]
    assert frozen["peaks"][1]["links"]["fwhm"] == {"to": "A"}


def test_ten_component_group_recovery():
    # Arbitrary simulated peak positions to check grouping and constrained arithmetic.
    centers = np.linspace(-7.2, 7.2, 10)
    heights = np.arange(10) + 10.0
    data = sum(
        formula(X, "gaussian", 0, center=c, width=0.85, height=h) for c, h in zip(centers, heights)
    )
    peaks = [
        dict(
            P,
            id=f"s{i}",
            center=c,
            group="U" if i % 3 == 0 else "V",
            fwhm=0.85,
            fixed=["center", "fwhm"],
        )
        for i, c in enumerate(centers)
    ]
    a = calc(peaks, data, mode="optimize")
    b = calc([dict(p, height=5.0) for p in peaks], data, mode="optimize")
    assert a["status"] == b["status"] == "converged"
    assert a["group_fractions"]["U"] == pytest.approx(heights[::3].sum() / heights.sum(), abs=1e-9)
    assert b["group_fractions"] == pytest.approx(a["group_fractions"], abs=1e-9)
    for p, height in zip(a["peaks"], heights):
        assert p["height"] == pytest.approx(height, abs=1e-8)
