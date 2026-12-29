"""带物理尺度、永久排除区和诊断的吸光度基线。"""
from __future__ import annotations

import numpy as np

from .core import AnalysisError, Spectrum
from .processing import BaselineResult, _integer, _number, _region, _spacing


def _merge(regions):
    merged = []
    for lo, hi in sorted(regions):
        if merged and lo <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return merged


def _mask(x, regions):
    excluded = np.zeros(x.size, dtype=bool)
    for lo, hi in regions:
        a, b = x.searchsorted(lo), x.searchsorted(hi, side="right")
        if a == b:
            raise AnalysisError("empty_protection", "保护区内没有采样点")
        excluded[a:b] = True
    if excluded[0] or excluded[-1]:
        raise AnalysisError("unbounded_protection", "保护区两侧都需保留未遮蔽的采样点")
    return excluded


def _broad_bands(x, y, step, excluded, warnings):
    """只用去窄峰的辅助曲线找宽带。显式遮罩内的强度不参与位置判断。"""
    from scipy.ndimage import grey_opening, uniform_filter1d
    from scipy.signal import find_peaks, peak_widths

    # 开运算去掉孤立尖峰，再做一次短窗口均值。尺寸均按 cm⁻¹ 取整到奇数个点。
    if x[-1] - x[0] < 120 or x.size < 7:
        return [], []
    usable = ~excluded
    signal = np.interp(x, x[usable], y[usable])
    smooth = grey_opening(signal, size=2 * int(20 / step) + 1)
    smooth = uniform_filter1d(smooth, size=2 * int(12 / step) + 1)
    d2 = np.diff(signal, 2)
    noise = np.median(np.abs(d2 - np.median(d2))) / (0.67449 * np.sqrt(6))
    threshold = max(4 * noise, .005 * np.ptp(signal), 1e-12 * np.max(np.abs(y[usable])))
    ids, info = find_peaks(smooth, prominence=threshold, width=max(80 / step, 4),
                           wlen=max(3, 2 * int(750 / step) + 1))
    if not ids.size:
        return [], []
    prominence_data = tuple(info[k] for k in ("prominences", "left_bases", "right_bases"))
    _, _, left, right = peak_widths(smooth, ids, rel_height=.90, prominence_data=prominence_data)
    evidence = []
    def shoulder(i, bound, delta, prominence):
        """若走向肩部时明显回升，在相邻峰的谷底停止保护。"""
        side = smooth[i:bound + delta:delta]
        rises = np.flatnonzero(side - np.minimum.accumulate(side) > .15 * prominence)
        return int(i + delta * np.argmin(side[:rises[0]])) if rises.size else bound

    for i, width, lo, hi, prominence in zip(ids, info["widths"], left, right, info["prominences"]):
        # 高度差接近峰底时突然展宽，一般是多个峰共用了底座。
        if hi - lo > 2.5 * width:
            continue
        # 较窄的近邻让出谷底，保留对宽带边缘的观测约束。
        if np.any((info["widths"] > 2 * width) & (np.abs(ids - i) < 2 * info["widths"])):
            continue
        a = shoulder(i, max(1, int(np.floor(lo - .65 * width))), -1, prominence)
        b = shoulder(i, min(x.size - 2, int(np.ceil(hi + .65 * width))), 1, prominence)
        if a < 3 or b > x.size - 4:
            if "baseline_edge_band" not in warnings:
                warnings.append("baseline_edge_band")
            continue
        evidence.append({"center": float(x[i]), "width_cm": float(width * step),
                         "prominence": float(prominence), "threshold": float(threshold),
                         "region": [float(x[a]), float(x[b])]})
    return _merge([item["region"] for item in evidence]), evidence


def _whittaker(y, excluded, lam, p, max_iter, tol, diagnostics):
    """分解二阶差分惩罚的五对角正定矩阵，每轮都从方程中移除被保护的观测。"""
    from scipy.linalg import solveh_banded

    n = y.size
    # 去掉属于二阶差分零空间的端点直线，减少大常数项带来的舍入。
    trend = np.linspace(y[0], y[-1], n)
    signal = np.zeros_like(y)
    usable = ~excluded
    signal[usable] = y[usable] - trend[usable]
    # 下三角压缩的 D₂ᵀD₂。以叠加方式处理三点、四点短谱。
    penalty = np.zeros((3, n))
    penalty[0, :-2] += 1
    penalty[0, 1:-1] += 4
    penalty[0, 2:] += 1
    penalty[1, :-2] -= 2
    penalty[1, 1:-1] -= 2
    penalty[2, :-2] = 1
    penalty *= lam
    system = penalty.copy()
    weights = usable.astype(float)
    history = []
    eps = 64 * np.finfo(float).eps * np.max(np.abs(y[usable]))
    for _ in range(max_iter):
        system[0] = penalty[0] + weights
        fit = solveh_banded(system, weights * signal, lower=True)
        if not np.isfinite(fit).all():
            raise AnalysisError("baseline_failed", "基线计算产生非有限数值")
        updated = np.where(signal > fit, p, 1 - p)
        # 舍入精度内的平局保留原权重，避免极小残差翻转符号造成伪振荡。
        ties = np.abs(signal - fit) <= eps
        updated[ties] = weights[ties]
        updated[excluded] = 0
        change = float(np.sqrt(np.sum((updated - weights) ** 2) / np.sum(weights ** 2)))
        history.append(change)
        if change <= tol:
            break
        weights = updated
    diagnostics.update(iterations=len(history), tol_history=history, weights=weights.tolist(),
                       final_tolerance=history[-1], converged=history[-1] <= tol)
    if not diagnostics["converged"]:
        error = AnalysisError("baseline_not_converged", "基线迭代未收敛，已停止依赖本次校正的计算")
        error.diagnostics = diagnostics
        raise error
    return fit + trend


def _lower_hull(x, y, excluded):
    """按递增波数在线维护下凸壳，两点间的所有样本均在连线上或上方。"""
    hull = []
    for c in np.flatnonzero(~excluded):
        while len(hull) >= 2:
            a, b = hull[-2:]
            if (x[b] - x[a]) * (y[c] - y[b]) > (y[b] - y[a]) * (x[c] - x[b]):
                break
            hull.pop()
        hull.append(c)
    return x[hull], y[hull]


def _manual_points(s, anchors, regions, excluded):
    if not isinstance(anchors, (list, tuple)) or len(anchors) < 2:
        raise AnalysisError("anchors_required", "请给出至少两个基线锚点的波数")
    points = sorted(_number(v) for v in anchors)
    if len(set(points)) != len(points) or points[0] < s.x[0] or points[-1] > s.x[-1]:
        raise AnalysisError("invalid_anchors", "锚点须互不重复且落在输入谱内")
    if any(lo <= a <= hi for a in points for lo, hi in regions):
        raise AnalysisError("protected_anchor", "锚点不可位于保护区内")
    # 若锚点位于两采样点之间，只允许取自非保护区的观测。
    return np.asarray(points), np.interp(points, s.x[~excluded], s.y[~excluded])


def _interpolate(x, points, heights, method, warnings):
    if method == "pchip":
        from scipy.interpolate import PchipInterpolator

        values = PchipInterpolator(points, heights, extrapolate=False)(x)
    else:
        values = np.interp(x, points, heights)
    # 内部选取锚点时不延拓三次曲线，使用首尾线段的割线并单独标记外推。
    if x[0] < points[0] or x[-1] > points[-1]:
        warnings.append("baseline_anchor_extrapolation")
        for select, i, j in ((x < points[0], 0, 1), (x > points[-1], -1, -2)):
            slope = (heights[i] - heights[j]) / (points[i] - points[j])
            values[select] = heights[i] + slope * (x[select] - points[i])
    return values


def _bridge_overshoot(x, y, bg, excluded, diagnostics):
    """空白区的三次趋势可能越过两端包络。只对明显越界的区段改用直线。"""
    threshold = .005 * np.ptp(y[~excluded])
    bridges = []
    transitions = np.flatnonzero(np.diff(excluded))
    for i, end in transitions.reshape(-1, 2):
        j = end + 1
        gap = bg[i + 1:j]
        low, high = sorted((bg[i], bg[j]))
        excursion = max(low - np.min(gap), np.max(gap) - high)
        if excursion > threshold:
            bridges.append({"region": [float(x[i]), float(x[j])], "method": "linear",
                            "excursion": float(excursion), "threshold": float(threshold)})
            bg[i + 1:j] = np.interp(x[i + 1:j], x[[i, j]], bg[[i, j]])
    diagnostics["bridges"] = bridges
    if bridges:
        diagnostics["warnings"].append("baseline_overshoot_bridged")


def _quality(y, residual, excluded, warnings):
    scale = max(float(np.ptp(y)), float(np.max(np.abs(y))) * 1e-12, np.finfo(float).tiny)
    negative_fraction = float(np.mean(residual < -.01 * scale))
    negative_depth = max(0., -float(np.min(residual)) / scale)
    protected_fraction = float(np.mean(excluded))
    if negative_fraction > .10 or negative_depth > .05:
        warnings.append("baseline_negative_residual")
    if protected_fraction > .55:
        warnings.append("baseline_wide_protection")
    if np.count_nonzero(~excluded) < 4:
        warnings.append("baseline_few_support_points")
    return {"negative_fraction": negative_fraction, "negative_depth_ratio": negative_depth,
            "protected_fraction": protected_fraction}


def baseline(s: Spectrum, *, method="auto", protect=None, anchors=None, lam=1e6,
             p=.02, max_iter=50, tol=.001) -> BaselineResult:
    """从吸光度谱估计基线，保留原信号、独立背景和有符号残差。波数单位 cm⁻¹。"""
    import scipy

    if s.kind != "absorbance":
        raise AnalysisError("absorbance_required", "基线校正请使用吸光度谱，透过率请先显式换算")
    if s.x.size < 2:
        raise AnalysisError("insufficient_points", "基线至少需要两个采样点")
    if not isinstance(method, str) or method not in {"auto", "asls", "linear", "pchip", "rubberband"}:
        raise AnalysisError("invalid_baseline_method", "未知基线方法")
    if method not in {"linear", "pchip"} and anchors is not None:
        raise AnalysisError("invalid_anchors", "只有 linear 和 pchip 使用指定锚点")
    if protect is not None and not isinstance(protect, (list, tuple)):
        raise AnalysisError("invalid_region", "保护区须为波数端点对的列表")
    requested = _merge([_region(s, r) for r in (protect or [])])
    excluded = _mask(s.x, requested)
    recipe = {"method": method, "protect": requested}
    warnings = []
    diagnostics = {"method": method, "recipe": recipe, "warnings": warnings,
                   "auto_regions": [], "protected_regions": requested, "auto_evidence": [],
                   "anchor_points": [], "scipy": scipy.__version__, "numpy": np.__version__}
    try:
        with np.errstate(over="raise", divide="raise", invalid="raise"):
            if method in {"asls", "auto"}:
                step = _spacing(s)
                lam, p, tol = (_number(v) for v in (lam, p, tol))
                max_iter = _integer(max_iter, 1, 10_000)
                if lam <= 0 or not 0 < p < 1 or not 0 < tol < 1:
                    raise AnalysisError("invalid_baseline_parameters", "λ 须为正，p 和容差须在 0 和 1 之间")
                effective = lam / step**4
                if not 0 < effective < np.inf:
                    raise AnalysisError("baseline_failed", "波数尺度超出基线求解范围")
                recipe.update(lam=lam, p=p, tol=tol, max_iter=max_iter)
                diagnostics.update(step=step, effective_lam=effective, diff_order=2)
                if method == "auto":
                    regions, evidence = _broad_bands(s.x, s.y, step, excluded, warnings)
                    merged = _merge(requested + regions)
                    excluded = _mask(s.x, merged)
                    diagnostics.update(auto_regions=regions, auto_evidence=evidence,
                                       protected_regions=merged)
                bg = _whittaker(s.y, excluded, effective, p, max_iter, tol, diagnostics)
                if method == "auto":
                    _bridge_overshoot(s.x, s.y, bg, excluded, diagnostics)
            else:
                if (lam, p, max_iter, tol) != (1e6, .02, 50, .001):
                    raise AnalysisError("invalid_baseline_parameters", "该方法不使用 AsLS 迭代参数")
                if method == "rubberband":
                    points, heights = _lower_hull(s.x, s.y, excluded)
                else:
                    points, heights = _manual_points(s, anchors, requested, excluded)
                    recipe["anchors"] = points.tolist()
                diagnostics["anchor_points"] = np.column_stack((points, heights)).tolist()
                bg = _interpolate(s.x, points, heights, method, warnings)
            corrected = s.y - bg
            if not np.isfinite(corrected).all():
                raise AnalysisError("baseline_failed", "基线计算产生非有限数值")
            diagnostics["quality"] = _quality(s.y, corrected, excluded, warnings)
    except AnalysisError:
        raise
    except (ArithmeticError, ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
        raise AnalysisError("baseline_failed", "无法稳定求解基线，请核对采样间距、锚点与参数") from exc
    # 历史只描述可复现的共同方案。每条谱独有的权重、检测区和收敛过程存入诊断。
    params = {"method": method, "recipe": recipe}
    return BaselineResult(s.derive(corrected, op="baseline", params=params),
                          s.derive(bg, op="background", params=params), diagnostics)

