"""Locate measured maxima, then test their support on several physical scales."""
from __future__ import annotations

import numpy as np

from .core import AnalysisError, Spectrum
from .peaks import _zone, detect_peaks, select_peaks
from .processing import _number, _region, integrate


def _positive(value):
    value = _number(value, minimum=0)
    if value == 0:
        raise AnalysisError("invalid_parameter", "波数窗口、宽度和分辨率必须大于零")
    return value


def _smooth(x, y, step):
    """Return a physical Gaussian filter. Irregular grids use a scratch grid only."""
    from scipy.ndimage import gaussian_filter1d

    if np.allclose(np.diff(x), step, rtol=1e-5, atol=1e-10 * step):
        return lambda sigma: gaussian_filter1d(y, sigma / step, mode="nearest"), False
    n = min(3 * len(x), max(len(x), int(np.ceil((x[-1] - x[0]) / step)) + 1))
    grid = np.linspace(x[0], x[-1], n)
    values = np.interp(grid, x, y)
    spacing = grid[1] - grid[0]

    def smooth(sigma):
        filtered = gaussian_filter1d(values, sigma / spacing, mode="nearest")
        return np.interp(x, grid, filtered)

    return smooth, True


def _noise(x, y, smooth, unit, window):
    """Local robust dispersion of high-pass residuals, interpolated between windows."""
    residual = y - smooth(2 * unit)
    # At least nine samples in a neighbourhood, even with coarse input.
    stride = max(1, int(np.searchsorted(x, x[0] + window / 4)))
    anchors = np.unique(np.r_[np.arange(0, len(x), stride), len(x) - 1])
    left = np.searchsorted(x, x[anchors] - window / 2)
    right = np.searchsorted(x, x[anchors] + window / 2, side="right")
    levels = []
    for i, a, b in zip(anchors, left, right):
        interval = slice(max(0, min(a, i - 4)), max(b, i + 5))
        segment = residual[interval]
        diff = np.diff(y[interval]) / np.sqrt(2.)
        levels.append(1.4826 * max(np.median(np.abs(segment - np.median(segment))),
                                   np.median(np.abs(diff - np.median(diff)))))
    return np.interp(x, x[anchors], levels)


def _supports(x, peaks, prominence, smooth, unit):
    """A filtered crest votes for one measured maximum, never a new position."""
    from scipy.signal import find_peaks

    centers = x[peaks]
    votes = [{} for _ in peaks]
    for multiple in (.5, 1, 2, 4, 8, 16, 32, 64, 128):
        sigma = unit * multiple
        if sigma > (x[-1] - x[0]) / 4:
            break
        filtered = smooth(sigma)
        maxima, props = find_peaks(filtered, width=(None, None))
        left, right = np.interp([props["left_ips"], props["right_ips"]], np.arange(len(x)), x)
        radius = np.maximum(1.5 * sigma, .2 * (right - left))
        starts = np.searchsorted(centers, x[maxima] - radius)
        ends = np.searchsorted(centers, x[maxima] + radius, side="right")
        lo = np.searchsorted(x, x[maxima] - 12 * sigma)
        hi = np.searchsorted(x, x[maxima] + 12 * sigma, side="right")
        for a, b, i, l, r, strength in zip(starts, ends, maxima, lo, hi, props["prominences"]):
            if a < b:
                j = a + np.argmax(prominence[a:b])
                # A valley many bands away cannot establish local support.
                base = max(filtered[l:i + 1].min(), filtered[i:r].min())
                strength = min(strength, filtered[i] - base)
                votes[j][sigma] = max(votes[j].get(sigma, 0.), float(strength))
    return votes


def detect(spectrum: Spectrum, *, prominence=None, min_spacing=0, region=None,
           limit=None, polarity="auto", min_snr=5., min_width_cm1=None,
           max_width_cm1=None, noise_window_cm1=None,
           before_baseline: Spectrum | None = None) -> list[dict]:
    """Return all measured local maxima, including the reasons for exclusions."""
    import scipy
    from scipy.ndimage import median_filter
    from scipy.signal import find_peaks

    min_snr = _number(min_snr, minimum=0)
    lower = None if min_width_cm1 is None else _positive(min_width_cm1)
    upper = None if max_width_cm1 is None else _positive(max_width_cm1)
    if lower and upper and upper < lower:
        raise AnalysisError("invalid_parameter", "峰宽上限不能低于下限")
    if noise_window_cm1 is not None:
        noise_window_cm1 = _positive(noise_window_cm1)
    if spectrum.kind not in ("absorbance", "normalized") or polarity not in ("auto", "positive"):
        rows = detect_peaks(spectrum, prominence=prominence, min_spacing=min_spacing,
                            region=region, limit=limit, polarity=polarity)
        return [dict(row, method="local_extrema", flags=[]) for row in rows]

    x, y = spectrum.x, spectrum.y
    if len(x) < 3:
        raise AnalysisError("insufficient_points", "寻峰至少需要三个采样点")
    if before_baseline is not None and (not isinstance(before_baseline, Spectrum)
            or before_baseline.kind != spectrum.kind or not np.array_equal(x, before_baseline.x)):
        raise AnalysisError("invalid_baseline_reference", "校正前曲线须与寻峰曲线的波数轴和强度类型一致")
    if region is not None:
        region = _region(spectrum, region)
    step = float(np.median(np.diff(x)))
    span = float(x[-1] - x[0])
    resolution = spectrum.meta.get("resolution_cm1")
    if resolution is not None:
        resolution = _positive(resolution)
    unit = min(span / 2, max(step, (resolution or 0.) / 2))
    window = noise_window_cm1 or max(80 * unit, span / 25)
    smooth, scratch = _smooth(x, y, step)
    noise = _noise(x, y, smooth, unit, window)
    peaks, props = find_peaks(y, width=(None, None))
    left, right = np.interp([props["left_ips"], props["right_ips"]], np.arange(len(x)), x)
    votes = _supports(x, peaks, props["prominences"], smooth, unit)
    # One outlying pixel should not set the prominence floor for all bands.
    span_y = float(np.ptp(median_filter(y, size=3, mode="nearest")))
    if prominence is None:
        prominence = .002 * span_y
    filters = dict(prominence=prominence, min_spacing=min_spacing, region=region, limit=limit)

    candidates = []
    for j, index in enumerate(peaks):
        pos, height = float(x[index]), float(y[index])
        strength = float(props["prominences"][j])
        width = float(right[j] - left[j])
        interval = [float(left[j]), float(right[j])]
        local = float(noise[index])
        snr = strength / local if local > 0 else None
        scales = [sigma for sigma, amp in votes[j].items() if amp >= min_snr * local]
        flags = []
        if min(pos - x[0], x[-1] - pos) <= max(2 * unit, .65 * width):
            flags.append("edge")
        if props["widths"][j] < 1.5:
            flags.append("spike")
        if resolution and width < .7 * resolution:
            flags.append("below_resolution")
        if lower and width < lower:
            flags.append("too_narrow")
        if upper and width > upper:
            flags.append("too_wide")
        if strength < min_snr * local:
            flags.append("below_snr")
        if len(scales) < 2:
            flags.append("unstable_scale")
        chord_height = None
        if before_baseline is not None and width >= 8 * unit and strength < .02 * span_y:
            # A tilted straight line has zero chord height. A weak broad hump
            # created solely by the correction should not become a finding.
            ends = np.interp(interval, x, before_baseline.y)
            chord_height = float(before_baseline.y[index] - np.interp(pos, interval, ends))
            if chord_height < .1 * strength:
                flags.append("baseline_artifact")
        row = {
            "id": f"p{index}", "index": int(index), "position": pos,
            "intensity": height, "height": height, "kind": spectrum.kind,
            "region": _zone(pos), "polarity": "positive", "scipy": scipy.__version__,
            "method": "multiscale", "flags": flags, "prominence": strength,
            "width_cm1": width, "min_width_cm1": lower, "max_width_cm1": upper,
            "detection_area": integrate(spectrum, interval), "area_region": interval,
            "area_unit": spectrum.kind + "·cm^-1", "resolution_cm1": resolution,
            "scales_cm1": scales, "interpolated_for_detection": scratch,
            "noise_window_cm1": window, "local_noise": local, "min_snr": min_snr,
            "pre_baseline_chord_height": chord_height,
            "snr": snr if snr is not None and np.isfinite(snr) else None,
        }
        candidates.append(row)

    # A spike must not consume a limit slot or suppress a nearby genuine band.
    rows = select_peaks(candidates, **filters)
    chosen = [r for r in reversed(rows) if r["selected"]]
    centers = np.array([r["position"] for r in chosen])
    for row in rows:
        # Only flag measured, shallow crests on the flank of a stronger band.
        # Inflections without a local maximum are not synthetic peak records.
        row["review"] = None
        if row["flags"] != ["unstable_scale"] or row["prominence"] < row["threshold"]:
            continue
        pos = row["position"]
        i = centers.searchsorted(pos)
        if row["prominence"] < .25 * row["height"] and any(
                high["height"] > row["height"] and abs(high["position"] - pos) <= high["width_cm1"]
                for high in chosen[max(0, i - 1):i + 1]):
            row["review"] = "possible_shoulder"
    return rows
