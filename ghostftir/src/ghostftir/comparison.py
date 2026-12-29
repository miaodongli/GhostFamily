"""Directed sample relations and spectral arithmetic on physical coordinates."""
from __future__ import annotations

from itertools import combinations
from math import isfinite
import numpy as np

from .core import AnalysisError, Spectrum


def sample_pairs(names, *, mode="reference", reference=None, pairs=None):
    names = list(names)
    if len(set(names)) != len(names) or len(names) < 2:
        raise AnalysisError("invalid_samples", "比较需要至少两个不同样品")
    if mode == "reference" and reference in names:
        result = [(name, reference) for name in names if name != reference]
    elif mode == "sequential":
        result = list(zip(names[1:], names[:-1]))
    elif mode == "all":
        result = [(b, a) for a, b in combinations(names, 2)]
    elif mode == "custom" and pairs:
        result = []
        for pair in pairs:
            if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                raise AnalysisError("invalid_pair", "比较关系应为目标和参照两项")
            b, a = pair
            if a == b or a not in names or b not in names or (b, a) in result:
                raise AnalysisError("invalid_pair", "比较关系重复或样品无效")
            result.append((b, a))
    else:
        raise AnalysisError("invalid_relation", "请指定参照样品或有效的比较关系")
    return result


def _steps(s):
    # Per-sample diagnostics and normalization factors are not recipe options.
    dynamic = {"iterations", "final_tolerance", "converged", "divisor",
               "offset", "position"}
    return [(h["op"], {k: v for k, v in h["params"].items() if k not in dynamic})
            for h in s.history if h["op"] not in {"absorbance", "resample"}]


def incompatibility(b, a):
    if b.kind != a.kind or b.kind == "unknown":
        return "incompatible_unit"
    if _steps(b) != _steps(a):
        return "incompatible_processing"
    for key in ("resolution", "resolution_cm1", "acquisition"):
        if b.meta.get(key) != a.meta.get(key):
            return "incompatible_" + key
    return None


def difference(target: Spectrum, reference: Spectrum, *, k=1., region=None,
               interpolate=False) -> Spectrum:
    """B - k*A. No extrapolation, scaling, peak alignment or presentation shifts."""
    reason = incompatibility(target, reference)
    if reason:
        raise AnalysisError(reason, "请核对两谱单位、处理条件、采集方式和分辨率")
    if isinstance(k, bool) or not isinstance(k, (float, int)) or not isfinite(k):
        raise AnalysisError("invalid_factor", "差谱系数必须是有限实数")
    if type(interpolate) is not bool:
        raise AnalysisError("invalid_interpolation", "插值开关必须为布尔值")
    x, xr = target.x, reference.x
    lo, hi = max(x[0], xr[0]), min(x[-1], xr[-1])
    if region is not None:
        if (not isinstance(region, (list, tuple)) or len(region) != 2 or
                not all(isinstance(v, (float, int)) and isfinite(v) for v in region)):
            raise AnalysisError("invalid_region", "波数范围需要两个有限数值")
        lo, hi = max(lo, min(region)), min(hi, max(region))
    mask = (x >= lo) & (x <= hi)
    axis = x[mask]
    if axis.size < 2:
        raise AnalysisError("no_overlap", "共同范围内的采样点不足")
    refmask = (xr >= lo) & (xr <= hi)
    same = np.array_equal(axis, xr[refmask])
    if not same and not interpolate:
        raise AnalysisError("grid_mismatch", "采样网格不同，请明确是否允许线性插值")
    ry = reference.y[refmask] if same else np.interp(axis, xr, reference.y)
    params = {"target": target.name, "reference": reference.name, "k": k,
              "requested_range": region, "range": [float(axis[0]), float(axis[-1])],
              "grid": "exact" if same else "linear_on_target"}
    resolution = target.meta.get("resolution_cm1", target.meta.get("resolution"))
    if resolution is None:
        params["warning"] = "resolution_unverified"
    params["resolution_cm1"] = resolution
    scale = "" if k == 1 else f"({k:g})·"
    return Spectrum(axis, target.y[mask] - k * ry, target.kind,
                    f"{target.name} − {scale}{reference.name}", params,
                    ({"op": "difference", "params": params},))
