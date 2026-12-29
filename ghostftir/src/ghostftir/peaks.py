"""FTIR 候选峰、可逆筛选、区间定量和有方向的一对一配对。"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from math import isclose, isfinite

import numpy as np

from .core import AnalysisError, Spectrum
from .processing import _integer, _number, _region, integrate


def _zone(x):
    # 历史五区仅用于标记，不截断分区边界附近的峰。
    if 400 <= x <= 4000:
        return f"region_{5 - bisect_left((1000, 1500, 2000, 3000), x)}"
    return "outside"


def detect_peaks(spectrum: Spectrum, *, prominence=None, min_spacing=0, region=None,
                 limit=None, polarity="auto") -> list[dict]:
    """先在连续信号找全部局部极值，再按物理距离筛选。返回波数降序表。"""
    import scipy
    from scipy.signal import find_peaks

    if len(spectrum.x) < 3:
        raise AnalysisError("insufficient_points", "寻峰至少需要三个采样点")
    if spectrum.kind not in {"absorbance", "normalized", "derivative1", "derivative2",
                             "transmittance", "percent"}:
        raise AnalysisError("intensity_kind_required", "寻峰需要明确曲线含义")
    if polarity == "auto":
        minima = spectrum.kind in {"transmittance", "percent", "derivative2"}
        polarity = "negative" if minima else "positive"
    if polarity not in ("positive", "negative"):
        raise AnalysisError("invalid_polarity", "极值方向须为 auto、positive 或 negative")
    if region is not None:
        region = _region(spectrum, region)
    signal = spectrum.y if polarity == "positive" else -spectrum.y
    if prominence is None:
        floor = 0.02 if spectrum.kind == "absorbance" else 0.0
        prominence = max(floor, float(np.ptp(signal)) * 0.05)
    indices, properties = find_peaks(signal, prominence=(None, None))
    quantitative = spectrum.kind in {"absorbance", "normalized"} and polarity == "positive"
    candidates = []
    for index, value in zip(indices, properties["prominences"], strict=True):
        position = float(spectrum.x[index])
        intensity = float(spectrum.y[index])
        candidates.append({
            "id": f"p{index}", "index": int(index), "position": position,
            "intensity": intensity, "kind": spectrum.kind, "region": _zone(position),
            "prominence": float(value), "polarity": polarity, "scipy": scipy.__version__,
            "height": intensity if quantitative else None,
        })
    return select_peaks(candidates, prominence=prominence, min_spacing=min_spacing,
                        region=region, limit=limit)


def select_peaks(candidates: list[dict], *, prominence=None, min_spacing=0,
                 region=None, limit=None) -> list[dict]:
    """在已有候选上重新筛选，原列表和已保存的版本保持不变。"""
    if prominence is None:
        prominence = candidates[0].get("threshold", 0) if candidates else 0
    threshold = _number(prominence, minimum=0)
    spacing = _number(min_spacing, minimum=0)
    if limit is not None:
        limit = _integer(limit, 1, 1_000_000)
    if region is not None:
        if not isinstance(region, (list, tuple)) or len(region) != 2:
            raise AnalysisError("invalid_region", "峰筛选范围须有两个端点")
        low, high = sorted(_number(v) for v in region)
        if low == high:
            raise AnalysisError("invalid_region", "峰筛选范围须有宽度")

    def rank(i):
        peak = ordered[i]
        height = peak["intensity"] * (-1 if peak["polarity"] == "negative" else 1)
        return -peak["prominence"], -height, peak["position"], peak["index"]

    ordered = sorted((dict(row) for row in candidates), key=lambda peak: peak["position"])
    positions = [row["position"] for row in ordered]
    blocked = np.zeros(len(positions), dtype=bool)
    count = 0
    for i in sorted(range(len(ordered)), key=rank):
        row, center = ordered[i], positions[i]
        reason = None
        if row.get("method") == "multiscale" and row.get("flags"):
            reason = row["flags"][0]
        elif region is not None and not low <= center <= high:
            reason = "outside_region"
        elif row["prominence"] < threshold:
            reason = "below_prominence"
        elif blocked[i]:
            reason = "min_spacing"
        elif limit is not None and count >= limit:
            reason = "peak_limit"
        else:
            count += 1
            if spacing:
                # 开区间确保间距恰好等于阈值的峰得以保留。
                first = bisect_right(positions, center - spacing)
                last = bisect_left(positions, center + spacing)
                blocked[first:last] = True
        row.update(selected=reason is None, reason=reason, threshold=threshold,
                   selection_region=None if region is None else [low, high],
                   min_spacing=spacing, limit=limit)
    return ordered[::-1]


def peak_qc(spectrum: Spectrum, rows: list[dict]) -> list[str]:
    if any(row["selected"] for row in rows):
        return []
    return ["flat_spectrum" if np.ptp(spectrum.y) <= np.finfo(float).eps else "no_peaks_detected"]


def _local_line(s, windows, low, high):
    if s.kind != "absorbance" or any(h["op"] in ("baseline", "asls") for h in s.history):
        raise AnalysisError("invalid_local_baseline", "局部基线只用于未经基线校正的吸光度谱")
    if not isinstance(windows, (list, tuple)) or len(windows) != 2 or any(w is None for w in windows):
        raise AnalysisError("invalid_windows", "请各指定一个左、右基线窗口")
    left, right = sorted(_region(s, w) for w in windows)
    if left[1] > low or right[0] < high:
        raise AnalysisError("invalid_windows", "两个窗口应位于测量区间的两侧")
    points = []
    for a, b in (left, right):
        sl = slice(s.x.searchsorted(a), s.x.searchsorted(b, side="right"))
        if sl.stop - sl.start < 3:
            raise AnalysisError("insufficient_points", "每个基线窗口至少需要三个采样点")
        points.append([float(np.median(s.x[sl])), float(np.median(s.y[sl]))])
    return [list(left), list(right)], points


def _band(s: Spectrum, region, candidates, windows):
    low, high = _region(s, region)
    if candidates is None:
        # Preserve the standalone 0.1 measurement API for caller-supplied spectra.
        from scipy.signal import find_peaks
        indices, _ = find_peaks(s.y)
    else:
        indices = np.array(sorted(p["index"] for p in candidates
                                  if p["selected"] and p["polarity"] == "positive"), dtype=int)
    inside = indices[(s.x[indices] > low) & (s.x[indices] < high)]
    area = integrate(s, [low, high])
    result = {"id": None, "position": None, "height": None, "area": area,
              "region": [low, high], "candidate_positions": s.x[inside].tolist(),
              "kind": s.kind, "height_unit": s.kind, "area_unit": s.kind + "·cm⁻¹",
              "status": "partial", "reason": None}
    slope = intercept = 0.
    if windows is not None:
        bounds, points = _local_line(s, windows, low, high)
        (x1, y1), (x2, y2) = points
        slope = (y2 - y1) / (x2 - x1)
        intercept = y1 - slope * x1
        result.update(baseline_windows=bounds, anchor_points=points,
                      area=area - (high - low) * (intercept + slope * (low + high) / 2))
        if not isfinite(result["area"]):
            raise AnalysisError("integration_failed", "局部基线积分超出数值范围")
    if len(inside) != 1:
        result["reason"] = "peak_ambiguous" if len(inside) else "peak_missing"
    else:
        i = inside[0]
        result.update(id=f"p{i}", position=float(s.x[i]), height=float(s.y[i] - (intercept + slope * s.x[i])),
                      status="ok")
    return result


def measure(spectrum: Spectrum, region, *, reference=None, min_reference=0,
            candidates=None, baseline_windows=None, reference_windows=None) -> dict:
    """区间内峰高和有符号积分。多峰时保留区间总面积，单峰量等待确认。"""
    if region is None:
        raise AnalysisError("invalid_region", "测量峰高与面积前请指定波数区间")
    if spectrum.kind not in {"absorbance", "normalized"}:
        raise AnalysisError("invalid_measurement_curve", "定量请选择吸光度或明确指定的归一化曲线")
    minimum = _number(min_reference, minimum=0)
    if (reference_windows is not None) != (reference is not None and baseline_windows is not None):
        raise AnalysisError("invalid_windows", "计算比值时，目标和参照需同时指定局部基线窗口")
    target = _band(spectrum, region, candidates, baseline_windows)
    target.update(height_ratio=None, area_ratio=None, reference=None, min_reference=minimum)
    if reference is None:
        return target
    ref = _band(spectrum, reference, candidates, reference_windows)
    target["reference"] = ref
    if target["reason"]:
        return target
    if ref["reason"]:
        target.update(status="partial", reason=ref["reason"].replace("peak_", "reference_"))
    elif ref["height"] <= minimum:
        target.update(status="partial", reason="reference_too_weak")
    else:
        target["height_ratio"] = target["height"] / ref["height"]
        if ref["area"] <= 0:
            target.update(status="partial", reason="invalid_reference_area")
        else:
            target["area_ratio"] = target["area"] / ref["area"]
        for field in ("height_ratio", "area_ratio"):
            if target[field] is not None and not isfinite(target[field]):
                target.update(status="partial", reason="invalid_ratio")
                target[field] = None
    return target


def _eligible(rows):
    """测量失败的行仍可单列诊断，但不进入配对。"""
    return [row for row in rows if row.get("selected", True) and row.get("position") is not None]


def _proposals(rows, other, tolerance):
    """按相对位置找邻居，保留所有容差内候选。等距离时不擅自决定。"""
    ordered = sorted(range(len(other)), key=lambda i: other[i]["position"])
    xs = [other[i]["position"] for i in ordered]
    proposals = []
    total = 0
    for row in rows:
        x = row["position"]
        left, right = bisect_left(xs, x - tolerance), bisect_right(xs, x + tolerance)
        total += right - left
        if total > 1_000_000:
            raise AnalysisError("too_many_matches", "候选对应过多，请缩小波数容差或先筛选峰")
        neighbors = sorted(ordered[left:right], key=lambda i: abs(other[i]["position"] - x))
        nearest = neighbors[0] if neighbors else None
        if len(neighbors) > 1 and isclose(abs(other[nearest]["position"] - x),
                                          abs(other[neighbors[1]]["position"] - x),
                                          abs_tol=1e-10, rel_tol=1e-12):
            nearest = None
        proposals.append((nearest, neighbors))
    return proposals


def compare_peaks(target: list[dict], reference: list[dict], *, tolerance=5,
                  comparable=True) -> list[dict]:
    """仅双方唯一最近的候选自动匹配，方向为目标减参照。其余候选待确认。"""
    tolerance = _number(tolerance, minimum=0)
    if not isinstance(comparable, bool):
        raise AnalysisError("invalid_comparability", "请明确指示两谱的处理和采集条件能否比较")
    goals, refs = _eligible(target), _eligible(reference)
    toward_ref = _proposals(goals, refs, tolerance)
    toward_goal = _proposals(refs, goals, tolerance)
    used = set()
    output = []

    def add(goal, ref, options):
        paired = goal is not None and ref is not None
        comparable_values = (paired and comparable and goal.get("kind") == ref.get("kind")
                             and goal.get("baseline_windows") == ref.get("baseline_windows")
                             and (goal.get("reference") or {}).get("baseline_windows")
                             == (ref.get("reference") or {}).get("baseline_windows"))
        if paired:
            status = "matched"
            reason = None if comparable_values else "incomparable_intensity"
        elif options:
            status, reason = "ambiguous", "no_unique_mutual_match"
        else:
            status, reason = "unmatched", "no_candidate_in_tolerance"
        item = {"target_id": goal.get("id") if goal else None,
                "reference_id": ref.get("id") if ref else None,
                "target_position": goal["position"] if goal else None,
                "reference_position": ref["position"] if ref else None,
                "status": status, "reason": reason, "tolerance": tolerance,
                "candidates": [{"id": opt.get("id"), "position": opt["position"]} for opt in options],
                "delta_position": goal["position"] - ref["position"] if paired else None}
        for role, peak in (("target", goal), ("reference", ref)):
            if peak is not None:
                item[role + "_region"] = peak.get("region")
                item[role + "_reason"] = peak.get("reason")
                denominator = peak.get("reference")
                if denominator:
                    item[role + "_ratio_reference"] = {
                        field: denominator[field] for field in ("region", "position", "height", "area")
                    }
        for field in ("height", "area", "height_ratio", "area_ratio"):
            a, b = (ref or {}).get(field), (goal or {}).get(field)
            item["target_" + field] = b
            item["reference_" + field] = a
            item["delta_" + field] = b - a if comparable_values and None not in (a, b) else None
        output.append(item)

    for i, (nearest, neighbors) in enumerate(toward_ref):
        matched = nearest is not None and toward_goal[nearest][0] == i
        if matched:
            used.add(nearest)
        add(goals[i], refs[nearest] if matched else None, [refs[j] for j in neighbors])
    for j, (_, neighbors) in enumerate(toward_goal):
        if j not in used:
            add(None, refs[j], [goals[i] for i in neighbors])
    return output
