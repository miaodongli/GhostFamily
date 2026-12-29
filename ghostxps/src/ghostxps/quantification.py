"""Survey candidate detection and researcher-confirmed elemental quantification."""

import json
from hashlib import sha256
from math import isfinite

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks

from .fitting import _background
from .model import Spectrum, XPSError
from .reference import lookup


def survey(s: Spectrum, *, prominence=None, distance=3.0, tolerance=2.0, smooth=0.65):
    for v in [distance, tolerance, smooth]:
        if not isfinite(v) or v < 0:
            raise XPSError("survey_settings", "距离、容差与平滑尺度必须是非负 eV")
    x, y = s.axis, s.y
    ascending = x[0] < x[-1]
    if not ascending:
        x, y = x[::-1], y[::-1]
    if len(x) < 5:
        raise XPSError("survey_range", "全谱寻峰至少需要 5 个点")
    step = float(np.median(np.diff(x)))
    if smooth and not np.allclose(np.diff(x), step, rtol=0.01, atol=1e-8):
        raise XPSError("irregular_grid", "非等步长请指定 smooth=0，在实测点上寻峰")
    profile = gaussian_filter1d(y, min(len(y), smooth / step)) if smooth else y
    noise = float(np.median(np.abs(np.diff(profile) - np.median(np.diff(profile)))) / 0.954)
    if prominence is None:
        prominence = max(6 * noise, 0.012 * float(np.ptp(profile)))
    if not isfinite(prominence) or prominence < 0:
        raise XPSError("prominence", "突出度必须非负")
    inds, info = find_peaks(profile, prominence=prominence)
    keep = []
    db = lookup(energy=s.energy)["rows"]
    warnings = []
    photon = s.meta.get("photon_ev")
    if photon is not None and isfinite(photon) and photon > 0:
        # Compare nominal hν - E as a second lookup only, never move the native axis.
        db += lookup(energy="KE" if s.energy == "BE" else "BE")["rows"]
        warnings.append("跨能量类型仅用文件光子能量减当前能量粗筛，未对原轴套用转换或校正。")
    elif s.energy == "KE":
        warnings.append("缺少光子能量，只能反查动能参考条目，不能识别结合能谱线。")
    for n in np.argsort(-info["prominences"]):
        i = inds[n]
        if any(abs(p["ev"] - x[i]) < distance for p in keep):
            continue
        ev = float(x[i])
        pairs = {}
        for ref in db:
            pos = ev if ref["energy"] == s.energy else photon - ev
            if ref["kind"] == "satellite" or abs(pos - ref["ev"]) > tolerance:
                continue
            k = (ref["element"], ref["line"])
            candidate = {
                "element": k[0],
                "line": k[1],
                "delta_ev": pos - ref["ev"],
                "reference_energy": ref["energy"],
                "reference": ref["id"],
                "kind": ref["kind"],
            }
            if k not in pairs or _rank(candidate) < _rank(pairs[k]):
                pairs[k] = candidate
        candidates = sorted(pairs.values(), key=_rank)
        keep.append(
            {"ev": ev, "prominence": float(info["prominences"][n]), "candidates": candidates}
        )
    return {
        "peaks": keep,
        "noise": noise,
        "prominence": prominence,
        "distance": distance,
        "tolerance": tolerance,
        "smooth": smooth,
        "energy": s.energy,
        "status": "review_required",
        "warnings": warnings,
        "reference_version": lookup()["version"],
    }


def _rank(candidate):
    # Atomic absorption edges are a fallback, with lower specificity than XPS references.
    return (candidate["kind"] == "edge", abs(candidate["delta_ev"]))


def quantify(
    s: Spectrum,
    *,
    lines,
    confirm=None,
    background="linear",
    window=1,
    tol=1e-8,
    max_iter=200,
    rsf_source=None,
):
    """Use user-supplied effective RSFs appropriate to the acquisition and selected lines."""
    if not isinstance(lines, list) or not lines:
        raise XPSError("quant_lines", "请指定谱线及参与定量的 Q 选择")
    settings = {
        "lines": lines,
        "background": background,
        "window": window,
        "tol": tol,
        "max_iter": max_iter,
        "rsf_source": rsf_source,
    }
    h = sha256(
        json.dumps(
            [s.id, s.shift, s.energy, s.unit, settings], sort_keys=True, allow_nan=False
        ).encode()
    )
    h.update(s.x.tobytes())
    h.update(s.y.tobytes())
    token = h.hexdigest()[:24]
    if confirm is not None and confirm != token:
        raise XPSError("stale_confirmation", "谱、校正或定量参数有变，请重新确认")
    rows = []
    problems = []
    active = {}
    for line in lines:
        if not isinstance(line, dict) or set(line) - {"element", "line", "region", "q", "rsf"}:
            raise XPSError("quant_fields", "请检查谱线字段")
        if not isinstance(line.get("q"), bool):
            raise XPSError("q", "每条线都必须明确给出布尔值 q")
        row = dict(line)
        rows.append(row)
        if not line["q"]:
            row["status"] = "excluded"
            continue
        el = line.get("element")
        label = line.get("line")
        if (
            not el
            or not label
            or el not in lookup()["elements"]
            or not isinstance(label, str)
            or not label.strip()
        ):
            raise XPSError("unassigned", "定量项须由研究者明确指定元素和谱线")
        if el in active:
            raise XPSError("duplicate_element", "同一元素请只选一个定量区，避免重复计量")
        region = line.get("region")
        if not isinstance(region, list) or len(region) != 2 or not all(map(isfinite, region)):
            raise XPSError("quant_region", "需要明确的积分区间")
        a, b = sorted(region)
        if a < s.axis.min() or b > s.axis.max() or a == b:
            raise XPSError("quant_region", "积分区间超出实测范围或宽度为零")
        if any(min(b, hi) > max(a, lo) for lo, hi in active.values()):
            raise XPSError("overlap", "定量区存在重复积分")
        active[el] = (a, b)
        mask = (s.axis >= a) & (s.axis <= b)
        x, y = s.axis[mask], s.y[mask]
        if len(x) < 3:
            raise XPSError("quant_region", "积分区间至少需要三个点")
        base, info = _background(x, y, background, window, tol, max_iter, s.energy)
        area = float(np.trapezoid(y - base, x)) * np.sign(x[-1] - x[0])
        row.update(area=float(area), area_unit=s.unit + " eV", background_info=info)
        rsf = line.get("rsf")
        if not (
            isinstance(rsf, (float, int))
            and not isinstance(rsf, bool)
            and isfinite(rsf)
            and rsf > 0
        ):
            problems.append(f"{el} 缺有效 RSF")
        if not isfinite(area) or area <= 0:
            problems.append(f"{el} 净面积非正或不可用")
    if not active:
        problems.append("没有参与定量的谱线")
    if not isinstance(rsf_source, str) or not rsf_source.strip():
        problems.append("缺适用于本次采集的有效 RSF 来源和条件")
    result = {
        "lines": rows,
        "issues": problems,
        "rsf_source": rsf_source,
        "confirmation": token,
        "status": "area_only" if problems else "review_required",
    }
    if problems or confirm is None:
        return result
    q = [r for r in rows if r["q"]]
    for r in q:
        r["corrected"] = r["area"] / r["rsf"]
    total = sum(r["corrected"] for r in q)
    if not isfinite(total) or total <= 0:
        raise XPSError("invalid_denominator", "校正面积分母无效")
    for r in q:
        r["atomic_percent"] = 100 * r["corrected"] / total
    return dict(result, status="confirmed")
