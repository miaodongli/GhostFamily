"""独立合成验收。pytest 核对判据和解析真值，直接运行本文件评估当前默认链。"""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import product
from math import erf, log, sqrt, pi

import numpy as np
import pytest

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.processing import integrate, process

# 固定条件见 docs/validation02.md。验收计算不读外部数据或旧版输出。
BACKGROUNDS = ("flat", "slope", "quadratic", "exp", "sigmoid")
SIGMAS = (0.0006, 0.0025)
SEEDS = (1709, 4999, 8671)
HOLDOUT_SEEDS = (30211, 42139, 82393)
STEPS = (0.5, 1.0, 2.0)
CENTERS = np.array([728.7, 1421.3, 2029.1, 3293.7])
WIDTHS = np.array([12., 28., 80., 220.])  # FWHM, cm⁻¹
HEIGHTS = (0.16, 0.44, 0.12, 0.28)
AREA_LIMITS = np.array([0.05, 0.05, 0.1, 0.1])
POSITION_LIMITS = np.array([2., 2., 8., 22.])


def _bands(centers):
    return [(c - 1.5 * w, c + 1.5 * w) for c, w in zip(centers, WIDTHS)]


def _geometry(background, sigma, seed):
    if seed not in HOLDOUT_SEEDS:
        return CENTERS, HEIGHTS
    # 形状随机数流独立于噪声，且不含采样步长。
    entropy = [24021991, BACKGROUNDS.index(background), SIGMAS.index(sigma), seed]
    rng = np.random.Generator(np.random.PCG64(entropy))
    return CENTERS + rng.uniform(-60, 60, 4), HEIGHTS * rng.uniform(.8, 1.2, 4)


def _exact_area(left, right, centers=CENTERS, heights=HEIGHTS):
    # 直接按原函数求积分，包含其他峰在此区间的尾部。
    total = 0.0
    for center, width, height in zip(centers, WIDTHS, heights):
        scale = 2 * sqrt(log(2)) / width
        total += (height * sqrt(pi) / (2 * scale)
                  * (erf((right - center) * scale) - erf((left - center) * scale)))
    return total


BANDS = _bands(CENTERS)
TRUTH = np.array([_exact_area(*band) for band in BANDS])


def _spec(background, sigma, seed, step, *, blank=False):
    # 三个网格严格嵌套，复用同一噪声实现。避免把另一次随机波动误计为密度效应。
    x = np.arange(400., 4000.5, .5)
    u = (x - 400) / 3600
    drift = {
        "flat": np.full_like(x, .07),
        "slope": .015 + .12 * u,
        "quadratic": .03 + .20 * (2 * u - 1) ** 2,
        "exp": .012 + .21 * np.exp(-3 * u),
        "sigmoid": .025 + .14 / (1 + np.exp(-14 * (u - .51))),
    }[background]
    rng = np.random.Generator(np.random.PCG64(seed))
    y = drift + rng.normal(0, sigma, len(x))
    if not blank:
        centers, heights = _geometry(background, sigma, seed)
        for c, w, h in zip(centers, WIDTHS, heights):
            y += h * np.exp(-4 * np.log(2) * ((x - c) / w) ** 2)
    stride = int(2 * step)
    return Spectrum(x[::stride], y[::stride], kind="absorbance")


def _matches(positions, centers=CENTERS):
    # 四个窗口严格不相交。每窗只有最近的报告峰能计入 TP。
    offsets = np.abs(centers[:, None] - np.asarray(positions))
    best = offsets.min(axis=1, initial=np.inf)
    return np.where(best <= WIDTHS / 2, best, np.nan)


def test_independent_band_area_reference():
    for step in STEPS:
        s = _spec("flat", 0., SEEDS[0], step)
        signal = Spectrum(s.x, s.y - .07)
        ratios = np.array([integrate(signal, band) for band in BANDS]) / TRUTH
        np.testing.assert_allclose(ratios, 1., rtol=0, atol=.001)


@pytest.mark.parametrize("bg", BACKGROUNDS)
def test_same_trace_across_densities(bg):
    a, b, c = (_spec(bg, SIGMAS[1], SEEDS[0], step) for step in STEPS)
    np.testing.assert_array_equal(a.y[::2], b.y)
    np.testing.assert_array_equal(a.y[::4], c.y)
    np.testing.assert_array_equal(a.x[::4], c.x)


def test_matching_keeps_duplicates_out_of_true_positive_count():
    matches = _matches([728.7, 729.4, 726.1, 1422.3, 1540.2, 3500])
    np.testing.assert_array_equal(matches, [0, 1, np.nan, np.nan])
    assert np.isnan(_matches([])).all()


@dataclass
class Trial:
    background: str
    sigma: float
    seed: int
    step: float
    count: int
    offsets: np.ndarray
    ratios: np.ndarray
    warnings: bool
    method: str


def _trial(bg, sigma, seed, step):
    from ghostftir.detection import detect
    s = _spec(bg, sigma, seed, step)
    processed = process(s, [{"op": "baseline"}])
    out = processed.spectrum
    positions = [r["position"] for r in detect(out, before_baseline=s) if r["selected"]]
    # 所有目标都计算固定区间积分。漏检也不能把难积分的峰排除掉。
    centers, heights = _geometry(bg, sigma, seed)
    bands = _bands(centers)
    truth = np.array([_exact_area(*band, centers, heights) for band in bands])
    ratios = np.array([integrate(out, band) for band in bands]) / truth
    diagnostics = processed.diagnostics[-1]
    return Trial(bg, sigma, seed, step, len(positions), _matches(positions, centers), ratios,
                 bool(processed.warnings or diagnostics.get("warnings")),
                 diagnostics["method"])


def _controls(seeds):
    from ghostftir.detection import detect
    false_counts = []
    for sigma, seed, step in product(SIGMAS, seeds, STEPS):
        blank = _spec("flat", sigma, seed, step, blank=True)
        out = process(blank, [{"op": "baseline"}]).spectrum
        false_counts.append(sum(bool(r["selected"]) for r in detect(out, before_baseline=blank)))
    print("blank trials, trials with FP, FP count:",
          len(false_counts), np.count_nonzero(false_counts), sum(false_counts))

    checks = _risk_checks(seeds[0])
    for label, (flagged, selected) in checks.items():
        print(f"{label}: flagged={flagged} selected={selected}")
    return not any(false_counts) and checks["edge"][0] and checks["spike"] == (True, False)


def _risk_checks(seed=1709):
    from ghostftir.detection import detect
    # 毛刺与边缘峰仅检验检出环节，避免另一算法先改变其形状。
    x = np.arange(400., 4001.)
    y = .002 * np.random.Generator(np.random.PCG64(seed)).normal(size=len(x))
    y += .2 * np.exp(-4 * np.log(2) * ((x - 404) / 18) ** 2)
    y[x == 1560.] += .35
    rows = detect(Spectrum(x, y, kind="absorbance"))
    checks = {}
    for label, position in (("edge", 404), ("spike", 1560)):
        nearby = [r for r in rows if abs(r["position"] - position) <= 2]
        flagged = any(r["reason"] == label or label in r["flags"] for r in nearby)
        selected = any(r["selected"] for r in nearby)
        checks[label] = flagged, selected
    return checks


def test_spike_rejected_and_edge_risk_visible():
    checks = _risk_checks()
    assert checks["spike"] == (True, False)
    assert checks["edge"][0]


def test_overprotection_warning():
    s = _spec("exp", SIGMAS[0], SEEDS[0], 1.)
    out = process(s, [{"op": "baseline", "protect": [[600, 3800]]}])
    assert "baseline_wide_protection" in out.diagnostics[-1]["warnings"]


def _summary(trials):
    errors = np.abs(np.array([t.ratios for t in trials]) - 1.)
    distances = np.array([t.offsets for t in trials])
    tp = int(np.isfinite(distances).sum())
    fp = sum(t.count for t in trials) - tp
    fn = distances.size - tp
    precision = tp / (tp + fp) if tp + fp else 0.
    recall = tp / (tp + fn)
    print(f"N={len(trials)} TP={tp} FP={fp} FN={fn} P={precision:.4%} R={recall:.4%}")
    return errors, distances, precision >= .95 and recall >= .95


def report(*, holdout=False):
    seeds = HOLDOUT_SEEDS if holdout else SEEDS
    print("validation group:", "holdout" if holdout else "development")
    trials = []
    failures = Counter()
    for case in product(BACKGROUNDS, SIGMAS, seeds, STEPS):
        try:
            trials.append(_trial(*case))
        except AnalysisError as exc:
            failures[exc.code] += 1
            print("failure:", case, exc.code)
    print("processing failures:", dict(failures))
    if not trials:
        return False
    print("baseline choices:", dict(Counter(t.method for t in trials)))
    errors, distances, passed = _summary(trials)
    passed &= not failures
    triples = defaultdict(list)
    for t in trials:
        triples[(t.background, t.sigma, t.seed)].append(t.ratios)
    spreads = np.array([np.ptp(values, axis=0) for values in triples.values()
                        if len(values) == len(STEPS)])
    print("complete grid triples:", len(spreads))
    print("FWHM | matched | max position | area P90/max | density P90/max")
    for i, width in enumerate(WIDTHS):
        col = distances[:, i]
        n = int(np.isfinite(col).sum())
        worst = np.nanmax(col) if n else np.inf
        area90, maxarea = np.quantile(errors[:, i], [.9, 1.])
        cross90, crossmax = (np.quantile(spreads[:, i], [.9, 1.])
                             if len(spreads) else (np.inf, np.inf))
        print(f"{width:g} | {n} | {worst:.3f} | {area90:.3%}/{maxarea:.3%}"
              f" | {cross90:.3%}/{crossmax:.3%}")
        passed &= worst <= POSITION_LIMITS[i] and area90 <= AREA_LIMITS[i] and crossmax <= .05
    warnings = np.array([t.warnings for t in trials])
    exceeded = (errors > AREA_LIMITS).any(axis=1)
    print("warning coverage (trials, warned, exceeded, exceeded and warned):",
          len(trials), warnings.sum(), exceeded.sum(), (exceeded & warnings).sum())
    for attr, choices in (("background", BACKGROUNDS), ("step", STEPS), ("sigma", SIGMAS)):
        for key in choices:
            subset = [t for t in trials if getattr(t, attr) == key]
            if subset:
                print(f"{attr}={key}", end=" ")
                group_errors, _, _ = _summary(subset)
                print("  area P90 by FWHM:", " ".join(
                    f"{v:.2%}" for v in np.quantile(group_errors, .9, axis=0)))
    return _controls(seeds) and bool(passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--holdout", action="store_true", help="单独运行冻结后的保留组")
    success = report(holdout=parser.parse_args().holdout)
    print("QUALITY GATES:", "PASS" if success else "FAIL")
    raise SystemExit(0 if success else 1)
