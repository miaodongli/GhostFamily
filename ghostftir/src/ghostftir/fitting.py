"""Independent, user-specified fits on spectra with an already chosen baseline.

All line shapes have unit apex before multiplication by peak height. Widths
are FWHM in cm^-1. The model has no implicit baseline or automatic peak count.
"""
from __future__ import annotations

import math
from numbers import Integral, Real
from typing import Iterable

import numpy as np
from scipy.integrate import trapezoid
from scipy.optimize import least_squares

from .core import AnalysisError, Spectrum


PARAMETERS = ("center", "fwhm", "height")
_LN2 = math.log(2)


def _number(value) -> float:
    if isinstance(value, Real) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise AnalysisError("fit_invalid_number", "拟合参数必须是有限实数")


def _pair(values) -> bool:
    return isinstance(values, (list, tuple)) and len(values) == 2


def normalize_config(config: dict) -> dict:
    """Validate and materialize a template without spectrum-dependent guesses."""
    if not isinstance(config, dict) or config.keys() - {"range", "peaks", "max_nfev"}:
        raise AnalysisError("fit_invalid_config", "拟合配置应只包含 range、peaks 和可选的 max_nfev")
    if not _pair(config.get("range")):
        raise AnalysisError("fit_invalid_range", "请指定拟合区间的两个端点")
    lo, hi = sorted(_number(v) for v in config["range"])
    if lo == hi:
        raise AnalysisError("fit_invalid_range", "拟合区间必须有非零宽度")
    limit = config.get("max_nfev", 2000)
    if not isinstance(limit, Integral) or isinstance(limit, bool) or limit <= 0:
        raise AnalysisError("fit_invalid_limit", "max_nfev 必须为正整数")
    if not isinstance(config.get("peaks"), (list, tuple)) or not config["peaks"]:
        raise AnalysisError("fit_missing_peaks", "至少指定一个拟合组分")

    peaks = []
    ids = set()
    defaults = {"center": (lo, hi), "fwhm": (0, None), "height": (0, None)}
    for index, peak in enumerate(config["peaks"], 1):
        if (not isinstance(peak, dict) or not set(PARAMETERS) <= peak.keys()
                or peak.keys() - {"id", "shape", "fixed", "bounds", *PARAMETERS}):
            raise AnalysisError("fit_invalid_peak", "每个组分都需要 center、fwhm、height，请检查字段名")
        label = peak.get("id", f"p{index}")
        if (not isinstance(label, str) or not label.isprintable() or label != label.strip()
                or not label or label[0] in "=+-@" or label in ids):
            raise AnalysisError("fit_invalid_id", "组分标识必须唯一、非空且不含公式或控制字符")
        ids.add(label)
        shape = peak.get("shape", "gaussian")
        if shape not in ("gaussian", "lorentzian"):
            raise AnalysisError("fit_invalid_shape", "峰形须指定为 gaussian 或 lorentzian")
        fixed = peak.get("fixed", [])
        bounds = peak.get("bounds", {})
        if (not isinstance(fixed, (list, tuple)) or any(k not in PARAMETERS for k in fixed)
                or len(fixed) != len(set(fixed))):
            raise AnalysisError("fit_invalid_fixed", "固定参数列表只能包含不重复的 center、fwhm 或 height")
        if not isinstance(bounds, dict) or bounds.keys() - set(PARAMETERS):
            raise AnalysisError("fit_invalid_bounds", "上下界只能作用于 center、fwhm 和 height")
        item = {"id": label, "shape": shape, "fixed": list(fixed), "bounds": {}}
        for key in PARAMETERS:
            value = _number(peak[key])
            limits = bounds.get(key, defaults[key])
            if not _pair(limits):
                raise AnalysisError("fit_invalid_bounds", "每个参数的上下界应为两个数，空界用 null")
            lower, upper = [default if v is None else _number(v)
                            for v, default in zip(limits, defaults[key])]
            if ((upper is not None and lower >= upper)
                    or (key == "center" and (lower < lo or upper > hi))
                    or (key != "center" and lower < 0)):
                raise AnalysisError("fit_invalid_bounds", "上下界无效，请用 fixed 固定参数，并检查中心范围和非负约束")
            if value < lower or (upper is not None and value > upper) or (key == "fwhm" and value == 0):
                raise AnalysisError("fit_initial_outside", "初值越界或半高全宽不为正")
            item[key] = value
            item["bounds"][key] = [float(lower), upper]
        peaks.append(item)
    return {"range": [lo, hi], "peaks": peaks, "max_nfev": int(limit)}


def _profile(shape, x, center, width, height):
    """Unit profile and derivatives of the scaled curve in PARAMETERS order."""
    u = 2 * (x - center) / width
    if shape == "gaussian":
        base = np.exp(-_LN2 * u**2)
        factor = _LN2 * base
    else:
        base = 1 / (1 + u**2)
        factor = base**2
    d_center = 4 * (height / width) * u * factor
    return base, (d_center, d_center * u / 2, base)


def _areas(shape, center, width, height, lo, hi):
    """Analytic full-model and truncated areas, independent of sample spacing."""
    left, right = 2 * (lo - center) / width, 2 * (hi - center) / width
    if shape == "gaussian":
        area = height * width * math.sqrt(math.pi / (4 * _LN2))
        scale = math.sqrt(_LN2)
        fraction = (math.erf(right * scale) - math.erf(left * scale)) / 2
    else:
        area = height * width * math.pi / 2
        fraction = (math.atan(right) - math.atan(left)) / math.pi
    if not math.isfinite(area):
        raise AnalysisError("fit_numeric_failure", "组分面积超出数值范围")
    return area, area * fraction


def _ill_conditioned(columns) -> bool:
    """Screen for indistinguishable profiles or locally redundant parameters."""
    if not columns:
        return False
    matrix = np.column_stack(columns)
    scales = np.linalg.norm(matrix, axis=0)
    if np.any(scales == 0) or matrix.shape[1] > matrix.shape[0]:
        return True
    singular = np.linalg.svd(matrix / scales, compute_uv=False)
    return bool(singular[-1] <= 1e-8 * singular[0])


def fit_spectrum(spectrum: Spectrum, config: dict) -> dict:
    """Fit one spectrum. Results contain ordinary JSON values, not live arrays."""
    config = normalize_config(config)
    if spectrum.kind not in ("absorbance", "normalized"):
        raise AnalysisError("fit_invalid_kind", "请提供已选择基线的吸光度或适用的归一化曲线")
    lo, hi = config["range"]
    if lo < spectrum.x[0] or hi > spectrum.x[-1]:
        raise AnalysisError("fit_coverage", "拟合区间超出当前光谱范围")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            return _fit(spectrum, config)
    except AnalysisError:
        raise
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
        raise AnalysisError("fit_numeric_failure", "拟合数值异常，请检查峰形、初值和约束") from exc


def _fit(spectrum, config):
    lo, hi = config["range"]
    peaks = config["peaks"]
    mask = (spectrum.x >= lo) & (spectrum.x <= hi)
    x, y = spectrum.x[mask], spectrum.y[mask]
    # Only free parameters enter the optimizer. Fixed values never undergo
    # an artificial perturbation to make an equal lower/upper bound legal.
    free = [(i, k) for i, peak in enumerate(peaks) for k in PARAMETERS if k not in peak["fixed"]]
    if len(x) < 3 or len(x) <= len(free):
        raise AnalysisError("fit_few_samples", "拟合采样点不足，需至少三个点且多于自由参数数目")
    shapes = [p["shape"] for p in peaks]
    initial = np.array([[p[k] for k in PARAMETERS] for p in peaks])
    rows = [i for i, _ in free]
    cols = [PARAMETERS.index(k) for _, k in free]

    def evaluate(values):
        params = initial.copy()
        params[rows, cols] = values
        profiles, derivatives = zip(*(_profile(s, x, *a) for s, a in zip(shapes, params)))
        components = np.array(profiles) * params[:, 2, None]
        jac = [derivatives[r][c] for r, c in zip(rows, cols)]
        return params, profiles, components, jac

    values = initial[rows, cols]
    converged, nfev, issues = None, 0, []
    bound_hits = [[] for _ in peaks]
    if free:
        lower, upper = zip(*(peaks[i]["bounds"][k] for i, k in free))
        upper = [np.inf if u is None else u for u in upper]
        solved = least_squares(
            lambda v: evaluate(v)[2].sum(axis=0) - y, values,
            jac=lambda v: np.column_stack(evaluate(v)[3]),
            bounds=(lower, upper), max_nfev=config["max_nfev"],
            ftol=1e-12, xtol=1e-12, gtol=1e-12,
        )
        converged, nfev, values = bool(solved.success), int(solved.nfev), solved.x
        if not converged:
            issues.append("fit_not_converged")
        for j, (i, key) in enumerate(free):
            if solved.active_mask[j] or any(
                math.isclose(values[j], b, rel_tol=1e-8, abs_tol=1e-9)
                for b in (lower[j], upper[j])
            ):
                bound_hits[i].append(key)
        if any(bound_hits):
            issues.append("fit_bound_active")
    else:
        # Evaluation of a fully specified model is not an estimated fit.
        issues.append("fit_all_fixed")

    params, profiles, components, jac = evaluate(values)
    if np.ptp(y) == 0 or np.max(y) <= 0:
        issues.append("fit_no_signal")
    if _ill_conditioned(profiles) or _ill_conditioned(jac):
        issues.append("fit_unresolved")
    if any(np.count_nonzero(np.abs(x - center) <= width / 2) < 2 for center, width, _ in params):
        issues.append("fit_undersampled")
    total = components.sum(axis=0)
    residual = y - total
    # Linear interpolation is for observed-area boundaries only. No invented
    # points contribute to the least-squares objective.
    interior = x[(x > lo) & (x < hi)]
    axis = np.r_[lo, interior, hi]
    integral = float(trapezoid(np.interp(axis, spectrum.x, spectrum.y), x=axis))
    result_peaks = []
    for i, (p, fitted) in enumerate(zip(peaks, params)):
        area, window = _areas(p["shape"], *fitted, lo, hi)
        result_peaks.append({
            "id": p["id"], "shape": p["shape"], **dict(zip(PARAMETERS, fitted.tolist())),
            "at_bounds": bound_hits[i], "area": None if issues else float(area),
            "area_window": None if issues else float(window),
        })
    return {
        "name": spectrum.name, "kind": spectrum.kind, "config": config,
        "status": "review" if issues else "ok", "issues": issues,
        "converged": converged, "nfev": nfev, "n_free": len(free),
        "range": [lo, hi], "integral": integral,
        "rmse": float(np.sqrt(np.mean(residual**2))),
        "x": x.tolist(), "y": y.tolist(), "total": total.tolist(), "residual": residual.tolist(),
        "components": components.tolist(), "peaks": result_peaks,
    }


def fit_batch(spectra: Iterable[Spectrum], config: dict) -> list[dict]:
    """One immutable user template; no warm starts or shared fit parameters."""
    template = normalize_config(config)
    results = []
    for spectrum in spectra:
        try:
            results.append(fit_spectrum(spectrum, template))
        except AnalysisError as exc:
            results.append({"name": spectrum.name, "status": "failed",
                            "code": exc.code, "message": exc.message})
    return results
