"""Backgrounds and researcher-defined XPS line models. All energy parameters are in eV."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from math import isclose, isfinite, log, log1p, pi, sqrt
from numbers import Integral, Real

import numpy as np
from scipy.integrate import cumulative_trapezoid, trapezoid
from scipy.optimize import least_squares
from scipy.special import erfcx

from .model import XPSError


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value):
        raise XPSError("invalid_parameter", f"{name} 必须是有限数值")
    return float(value)


def _count(value, name):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 1:
        raise XPSError("invalid_parameter", f"{name} 必须是正整数")
    return int(value)


def _xy(x, y):
    try:
        x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    except (ValueError, TypeError) as exc:
        raise XPSError("invalid_spectrum", "能量轴与信号必须为数值") from exc
    if (
        x.ndim != 1
        or x.shape != y.shape
        or x.size < 2
        or not np.isfinite(x).all()
        or not np.isfinite(y).all()
    ):
        raise XPSError("invalid_spectrum", "需要两个等长的一维有限数组，至少两个采样点")
    dx = np.diff(x)
    if not (np.all(dx > 0) or np.all(dx < 0)):
        raise XPSError("invalid_axis", "能量轴必须严格单调")
    return x, y


def _background(x, y, method, window, tol, max_iter, axis):
    if axis == "BE":
        axis = "binding"
    elif axis == "KE":
        axis = "kinetic"
    if method not in ("linear", "shirley"):
        raise XPSError("invalid_background", "背景只能为 linear 或 shirley")
    if axis not in ("binding", "kinetic"):
        raise XPSError("invalid_axis", "axis 只能为 binding 或 kinetic")
    window = _count(window, "window")
    max_iter = _count(max_iter, "max_iter")
    tol = _number(tol, "tol")
    if 2 * window > len(x) or not 0 < tol < 1:
        raise XPSError("invalid_background", "两端窗口必须互不重叠，tol 必须介于 0 和 1 之间")
    # Work from high kinetic energy to low kinetic energy, even on irregular axes.
    reverse = (x[0] > x[-1]) == (axis == "binding")
    s = slice(None, None, -1 if reverse else 1)
    e = x[s] if axis == "binding" else -x[s]
    intensity = y[s]
    start = float(np.mean(intensity[:window]))
    end = float(np.mean(intensity[-window:]))
    step = end - start
    curve = start + step * ((e - e[0]) / (e[-1] - e[0]))
    info = {
        "method": method,
        "axis": axis,
        "window": window,
        "direction": "descending" if x[0] > x[-1] else "ascending",
        "start": float(curve[s][0]),
        "end": float(curve[s][-1]),
    }
    if method == "linear":
        return curve[s], info
    if step <= 0:
        raise XPSError(
            "shirley_endpoints", "Shirley 要求低动能端强度高于高动能端，请检查端点或明确选择 linear"
        )
    for iteration in range(1, max_iter + 1):
        integral = cumulative_trapezoid(intensity - curve, e, initial=0)
        net = integral[-1]
        scale = (e[-1] - e[0]) * max(float(np.max(np.abs(intensity))), abs(step))
        if not np.isfinite(net) or net <= 32 * np.finfo(float).eps * scale:
            raise XPSError("shirley_area", f"Shirley 第 {iteration} 次迭代净面积非正或退化")
        updated = start + step * (integral / net)
        delta = float(np.max(np.abs(updated - curve)) / step)
        curve = updated
        if delta <= tol:
            info.update(
                tol=tol,
                max_iter=max_iter,
                iterations=iteration,
                relative_change=delta,
                stop="converged",
            )
            return curve[s], info
    raise XPSError(
        "shirley_limit", f"Shirley 达到 {max_iter} 次迭代上限，变化 {delta:.3g} 超过 {tol:g}"
    )


def baseline(x, y, method="linear", *, window=1, tol=1e-8, max_iter=200, axis="binding"):
    """Compute a background over the supplied region, preserving sample order."""
    x, y = _xy(x, y)
    return _background(x, y, method, window, tol, max_iter, axis)[0]


_LOG2 = log(2.0)
_GAUSS_AREA = sqrt(pi / _LOG2) / 2
_LORENTZ_AREA = pi / 2
_SHAPES = ("gaussian", "lorentzian", "gl_product", "gl_sum")


def _product_scale(m):
    # Adjust the two component widths so input FWHM is the actual half-height width.
    q = 1.0
    g = _LOG2 * (1 - m)
    for _ in range(6):
        error = g * q + log1p(m * q) - _LOG2
        if abs(error) < 2e-16:
            break
        q -= error / (g + m / (1 + m * q))
    return q


def _unit_area(shape, m):
    """Full area for unit height and unit FWHM, m being a fraction."""
    if shape == "gaussian" or m < 1e-15:
        return _GAUSS_AREA
    if shape == "lorentzian" or m == 1:
        return _LORENTZ_AREA
    if shape == "gl_sum":
        return (1 - m) * _GAUSS_AREA + m * _LORENTZ_AREA
    q = _product_scale(m)
    return float(pi * erfcx(sqrt(_LOG2 * (1 - m) / m)) / (2 * sqrt(m * q)))


def _profile(x, center, height, fwhm, shape, m):
    t = np.square(2 * (x - center) / fwhm)
    if shape == "gaussian" or m < 1e-15:
        return height * np.exp(-_LOG2 * t)
    if shape == "lorentzian" or m == 1:
        return height / (1 + t)
    if shape == "gl_sum":
        return height * ((1 - m) * np.exp(-_LOG2 * t) + m / (1 + t))
    t *= _product_scale(m)
    return height * np.exp(-_LOG2 * (1 - m) * t) / (1 + m * t)


@dataclass
class _Variable:
    name: str
    value: float
    lower: float
    upper: float
    fixed: bool
    index: int | None = None


def _pair(values, name):
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        raise XPSError("invalid_parameter", f"{name} 需要两个数值")
    return tuple(_number(v, name) for v in values)


def _reject_extra(mapping, allowed, label):
    if not isinstance(mapping, dict):
        raise XPSError("invalid_parameter", f"{label} 必须为对象")
    bad = set(mapping) - set(allowed)
    if bad:
        raise XPSError("invalid_parameter", f"{label} 不支持 {', '.join(map(str, bad))}")


class _Model:
    """Compile parameter links once. An affine linked bound narrows its source bound."""

    def __init__(self, peaks, lo, hi):
        if not isinstance(peaks, (list, tuple)) or not peaks:
            raise XPSError("invalid_peak", "需由研究者指定至少一个组分")
        self.peaks = {}
        self.fields = {}
        self.refs = {}
        self.area_links = {}
        self.variables = []
        self.limits = {
            "center": (lo, hi),
            "height": (0.0, np.inf),
            "fwhm": (np.finfo(float).eps * max(abs(lo), abs(hi), 1), np.inf),
            "mix": (0.0, 100.0),
        }
        for p in peaks:
            _reject_extra(
                p,
                {
                    "id",
                    "shape",
                    "center",
                    "height",
                    "fwhm",
                    "mix",
                    "fixed",
                    "bounds",
                    "links",
                    "group",
                },
                "peak",
            )
            name = p.get("id")
            if not isinstance(name, str) or not name.strip() or name in self.peaks:
                raise XPSError("invalid_peak", "组分 id 必须是唯一的非空字符串")
            if "group" in p and (not isinstance(p["group"], str) or not p["group"].strip()):
                raise XPSError("invalid_peak", f"{name}.group 需要非空字符串")
            if p.get("shape") not in _SHAPES:
                raise XPSError("invalid_peak", f"{name} 的峰型未指定或不支持")
            fields = ["center", "height", "fwhm"]
            if p["shape"].startswith("gl_"):
                fields.append("mix")
            elif "mix" in p:
                raise XPSError("invalid_peak", f"纯峰 {name} 不接受 mix")
            links, bounds, fixed = p.get("links", {}), p.get("bounds", {}), p.get("fixed", [])
            _reject_extra(links, [*fields, "area"], f"{name}.links")
            _reject_extra(bounds, fields, f"{name}.bounds")
            if not isinstance(fixed, (list, tuple)) or not all(k in fields for k in fixed):
                raise XPSError("invalid_peak", f"{name}.fixed 必须由该峰有效参数名组成")
            if set(fixed) & links.keys():
                raise XPSError("constraint_conflict", f"{name} 同一参数不能既固定又联动")
            if "area" in links:
                if "height" in links or "height" in fixed or "height" in bounds:
                    raise XPSError("constraint_conflict", f"{name} 面积联动与峰高约束冲突")
                fields.remove("height")
                self.area_links[name] = links["area"]
            self.peaks[name] = deepcopy(p)
            self.fields[name] = fields

        for name, fields in self.fields.items():
            for key in fields:
                self._resolve(name, key, set())
        self.area_order = []
        for name in self.area_links:
            self._area_order(name, set())
        self.free = [var for var in self.variables if not var.fixed]
        for i, var in enumerate(self.free):
            var.index = i
        self.start = np.array([v.value for v in self.free])
        self.initial = self.unpack(self.start)
        for name, p in self.peaks.items():
            for key in ("center", "height", "fwhm", "mix"):
                if key in p and not isclose(
                    self.initial[name][key], _number(p[key], key), rel_tol=1e-8, abs_tol=1e-10
                ):
                    raise XPSError("constraint_conflict", f"{name}.{key} 初值与联动计算不一致")

    def _target(self, link, field, name):
        keys = {"to", "ratio", "offset"} if field != "area" else {"to", "ratio"}
        _reject_extra(link, keys, f"{name}.links.{field}")
        target = link.get("to")
        if not isinstance(target, str) or target not in self.peaks:
            raise XPSError("invalid_link", f"{name}.{field} 的目标组分不存在")
        ratio = _number(link.get("ratio", 1), "ratio")
        offset = _number(link.get("offset", 0), "offset")
        if ratio <= 0:
            raise XPSError("invalid_link", "联动比例必须为正值")
        return target, ratio, offset

    def _resolve(self, name, key, path):
        ref = name, key
        if ref in self.refs:
            return self.refs[ref]
        label = f"{name}.{key}"
        if name in path or key not in self.fields[name]:
            raise XPSError("invalid_link", f"{label} 联动出现循环或目标无此独立参数")
        p = self.peaks[name]
        lo, hi = self.limits[key]
        if key in p.get("bounds", {}):
            a, b = _pair(p["bounds"][key], label)
            if (
                a >= b
                or (key == "mix" and (a < 0 or b > 100))
                or (key in ("fwhm", "height") and a < 0)
            ):
                raise XPSError("invalid_bounds", f"{label} 上下界无效")
            lo, hi = max(lo, a), min(hi, b)
        if key in p.get("links", {}):
            target, ratio, offset = self._target(p["links"][key], key, name)
            var, scale, shift = self._resolve(target, key, path | {name})
            scale, shift = scale * ratio, shift * ratio + offset
            if scale == 0:
                raise XPSError("invalid_link", f"{label} 联动比例过小")
            var.lower = max(var.lower, (lo - shift) / scale)
            var.upper = min(var.upper, (hi - shift) / scale)
        else:
            var = _Variable(label, _number(p.get(key), label), lo, hi, key in p.get("fixed", []))
            self.variables.append(var)
            scale, shift = 1, 0
        if (
            not isfinite(scale)
            or scale <= 0
            or not isfinite(shift)
            or var.lower >= var.upper
            or not var.lower <= var.value <= var.upper
        ):
            raise XPSError("invalid_bounds", f"{label} 初值越界或约束矛盾")
        self.refs[ref] = var, scale, shift
        return self.refs[ref]

    def _area_order(self, name, path):
        if name in path:
            raise XPSError("invalid_link", f"{name}.area 面积联动出现循环")
        if name not in self.area_links or name in self.area_order:
            return
        target, ratio, _ = self._target(self.area_links[name], "area", name)
        self._area_order(target, path | {name})
        self.area_links[name] = target, ratio
        self.area_order.append(name)

    def unpack(self, values):
        table = {name: {} for name in self.peaks}
        for (name, key), (var, scale, shift) in self.refs.items():
            value = var.value if var.fixed else float(values[var.index])
            table[name][key] = scale * value + shift
        for name, params in table.items():
            s = self.peaks[name]["shape"]
            m = params["mix"] / 100 if "mix" in params else float(s == "lorentzian")
            # Roundoff at an affine link boundary must not invalidate a pure limit.
            m = min(1.0, max(0.0, m))
            params["unit"] = params["fwhm"] * _unit_area(s, m)
            params["m"] = m
        for name in self.area_order:
            target, ratio = self.area_links[name]
            src = table[target]
            table[name]["height"] = src["height"] * src["unit"] * ratio / table[name]["unit"]
        return table

    def curves(self, x, values):
        return {
            name: _profile(
                x, p["center"], p["height"], p["fwhm"], self.peaks[name]["shape"], p["m"]
            )
            for name, p in self.unpack(values).items()
        }


def _optimize(model, x, signal, max_nfev, warnings):
    if not model.free:
        raise XPSError("no_free_parameters", "没有自由参数，请使用 fixed 计算")
    if len(model.free) >= x.size:
        raise XPSError("underdetermined", "自由参数数目必须少于采样点数")

    def error(values):
        return sum(model.curves(x, values).values()) - signal

    # A small initial height can make the initial Jacobian almost insensitive
    # to width and center. Scale by signal amplitude and physical units instead.
    amplitude = float(np.max(np.abs(signal))) or 1.0
    scales = {"center": 1.0, "height": amplitude, "fwhm": 1.0, "mix": 100.0}
    scale = np.array([scales[v.name.rsplit(".", 1)[1]] for v in model.free])
    try:
        result = least_squares(
            error,
            model.start,
            method="trf",
            x_scale=scale,
            bounds=([v.lower for v in model.free], [v.upper for v in model.free]),
            max_nfev=max_nfev,
        )
    except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
        raise XPSError("optimization_error", "优化失败，请检查初值、约束和参数量级") from exc
    if not result.success:
        warnings.append("not_converged: 优化未收敛，不宜据此解释分峰占比")
    # Scale out differing units before checking near-linear dependence.
    norms = np.linalg.norm(result.jac, axis=0)
    unit_jac = result.jac / np.where(norms > 0, norms, 1)
    sv = np.linalg.svd(unit_jac, compute_uv=False)
    if sv[-1] <= 1e-6 * sv[0]:
        warnings.append("ill_conditioned: 参数响应线性相关或过弱，组分难以独立辨识")
    for var, step, value in zip(model.free, result.active_mask, result.x):
        if (
            step
            or isclose(value, var.lower, abs_tol=1e-7)
            or isclose(value, var.upper, abs_tol=1e-7)
        ):
            warnings.append(f"bound: {var.name} 接近约束边界")
    return result.x, {
        "stop": result.message,
        "nfev": int(result.nfev),
        "max_nfev": max_nfev,
        "free": [v.name for v in model.free],
        "converged": bool(result.success),
    }


def _check_residuals(x, y, residual, rows, warnings):
    step = float(np.median(abs(np.diff(x))))
    differences = np.diff(residual)
    noise = 1.4826 * np.median(abs(differences - np.median(differences))) / sqrt(2)
    for i, row in enumerate(rows):
        name = row["id"]
        w = row["fwhm"]
        c = row["center"]
        if w < 2 * step:
            warnings.append(f"undersampled: {name} 的半高宽不足两个中位采样间隔")
        if row["height"] <= 3 * noise:
            warnings.append(f"weak_signal: {name} 峰高接近残差噪声，峰宽、面积或混合比可能不可靠")
        if c - w / 2 < x.min() or c + w / 2 > x.max():
            warnings.append(f"truncated: {name} 的半高区间越出拟合范围")
        for other in rows[:i]:
            if abs(c - other["center"]) < 0.5 * min(w, other["fwhm"]):
                warnings.append(f"overlap: {name} 与 {other['id']} 强重叠，需复核约束和初值")
    power = residual @ residual
    if power > 1e-18 * (y @ y) and abs(residual[1:] @ residual[:-1]) > 0.6 * power:
        warnings.append("structured_residual: 相邻残差相关，需检查背景、峰型及组分选择")


def fit(
    x,
    y,
    *,
    region,
    peaks,
    mode="fixed",
    background="linear",
    window=1,
    tol=1e-8,
    max_iter=200,
    axis="binding",
    max_nfev=2000,
):
    """Evaluate exactly as entered or optimize free parameters by unweighted least squares.

    x, y, background, components, envelope and residual are local arrays in acquisition
    order. Fractions refer to full fitted areas, not a measurement of concentration.
    """
    if mode not in ("fixed", "optimize"):
        raise XPSError("invalid_mode", "分峰仅支持 fixed 或 optimize")
    max_nfev = _count(max_nfev, "max_nfev")
    x, y = _xy(x, y)
    lo, hi = sorted(_pair(region, "region"))
    ordered = x if x[0] < x[-1] else x[::-1]
    if (
        lo == hi
        or lo < ordered[0] - (ordered[1] - ordered[0]) / 2
        or hi > ordered[-1] + (ordered[-1] - ordered[-2]) / 2
    ):
        raise XPSError("region_range", "拟合区间无宽度或超出实测范围")
    mask = (x >= lo) & (x <= hi)
    x, y = x[mask], y[mask]
    if x.size < 3:
        raise XPSError("region_range", "分峰区间至少需要三个采样点")
    bg, info = _background(x, y, background, window, tol, max_iter, axis)
    model = _Model(peaks, lo, hi)
    warnings = []
    status = mode
    values, optimizer = model.start, None
    if mode == "optimize":
        values, optimizer = _optimize(model, x, y - bg, max_nfev, warnings)
        status = "converged" if optimizer["converged"] else "not_converged"

    curves = model.curves(x, values)
    envelope = bg + sum(curves.values())
    residual = y - envelope
    rows = []
    groups = defaultdict(float)
    for name, params in model.unpack(values).items():
        source = model.peaks[name]
        area = params["unit"] * params["height"]
        row = {
            "id": name,
            "shape": source["shape"],
            "area": area,
            "area_window": abs(float(trapezoid(curves[name], x))),
            "fixed": source.get("fixed", []),
            "bounds": source.get("bounds", {}),
            "links": source.get("links", {}),
        }
        if "group" in source:
            row["group"] = source["group"]
            groups[source["group"]] += area
        row["initial"] = {}
        for key in ("center", "height", "fwhm", "mix"):
            if key in params:
                row[key] = params[key]
                row["initial"][key] = model.initial[name][key]
        rows.append(row)
    total = sum(row["area"] for row in rows)
    if not isfinite(total) or not np.isfinite(residual).all():
        raise XPSError("numeric_range", "峰参数超出可计算范围")
    if total == 0:
        warnings.append("zero_area: 组分总面积为零，无法计算占比")
    for row in rows:
        row["fraction"] = row["area"] / total if total > 0 else None
    fractions = {}
    if groups and any("group" not in row for row in rows):
        warnings.append("incomplete_groups: 存在未分组的组分，不计算组占比")
    elif groups and total > 0:
        fractions = {key: value / total for key, value in groups.items()}
    _check_residuals(x, y, residual, rows, warnings)
    return {
        "mode": mode,
        "status": status,
        "optimizer": optimizer,
        "region": [lo, hi],
        "x": x,
        "y": y,
        "background": bg,
        "background_info": info,
        "envelope": envelope,
        "components": curves,
        "residual": residual,
        "peaks": rows,
        "warnings": warnings,
        "rmse": float(np.sqrt(np.mean(residual**2))),
        "group_fractions": fractions,
    }
