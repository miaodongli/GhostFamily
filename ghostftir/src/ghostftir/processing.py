"""有序光谱变换。每一步生成新曲线，独立保留原谱、基线与诊断。"""
from __future__ import annotations

from dataclasses import dataclass, field
from inspect import signature
from math import factorial, isfinite
from numbers import Integral, Real

import numpy as np

from .core import Spectrum, AnalysisError


@dataclass
class ProcessingResult:
    spectrum: Spectrum
    stages: list[Spectrum] = field(default_factory=list)
    baselines: list[Spectrum] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    diagnostics: list[dict] = field(default_factory=list)


@dataclass
class BaselineResult:
    spectrum: Spectrum
    baseline: Spectrum
    diagnostics: dict


def _number(value, *, minimum=None):
    if isinstance(value, Real) and not isinstance(value, bool):
        try:
            result = float(value)
            if isfinite(result) and (minimum is None or result >= minimum):
                return result
        except OverflowError:
            pass
    raise AnalysisError("invalid_parameter", "计算参数须为范围内的有限实数")


def _integer(value, minimum, maximum):
    if not isinstance(value, Integral) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise AnalysisError("invalid_parameter", "计算参数须为范围内的整数")
    return int(value)


def _region(s: Spectrum, region):
    """区间可按任一方向输入。精确落在采样区间内才允许后续插值。"""
    if region is None:
        region = [s.x[0], s.x[-1]]
    if not isinstance(region, (list, tuple)) or len(region) != 2:
        raise AnalysisError("invalid_region", "请给出波数区间的两个端点")
    low, high = sorted(_number(bound) for bound in region)
    if low == high:
        raise AnalysisError("invalid_region", "波数区间必须有宽度")
    if low < s.x[0] or high > s.x[-1]:
        raise AnalysisError("region_out_of_range", "指定区间超出这条光谱的覆盖范围，不能外推")
    return low, high


def integrate(s: Spectrum, region=None) -> float:
    """区间有符号梯形积分。端点不在采样网格时，只线性插入两个边界。"""
    from scipy.integrate import trapezoid

    low, high = _region(s, region)
    interior = slice(s.x.searchsorted(low, side="right"), s.x.searchsorted(high))
    left, right = np.interp([low, high], s.x, s.y)
    x = np.r_[low, s.x[interior], high]
    y = np.r_[left, s.y[interior], right]
    with np.errstate(over="ignore", invalid="ignore"):
        area = float(trapezoid(y, x))
    if not isfinite(area):
        raise AnalysisError("integration_failed", "积分超出可计算的数值范围")
    return area


def _spacing(s: Spectrum) -> float:
    if s.x.size < 3:
        raise AnalysisError("insufficient_points", "该处理至少需要三个采样点")
    step = float((s.x[-1] - s.x[0]) / (s.x.size - 1))
    if not isfinite(step) or not np.allclose(np.diff(s.x), step, rtol=1e-5, atol=1e-10 * step):
        raise AnalysisError("irregular_spacing", "该算法要求等距采样，请先明确指定重采样网格")
    return step


def resample(s: Spectrum, *, step, region=None) -> Spectrum:
    """使用升序网格，最后一点在请求上限以内，不凑齐短尾段。"""
    low, high = _region(s, region)
    step = _number(step, minimum=0)
    if step == 0 or step > high - low:
        raise AnalysisError("invalid_step", "重采样步长须大于零且不能超出区间宽度")
    intervals = (high - low) / step
    if intervals >= 1_000_000:
        raise AnalysisError("grid_too_large", "重采样网格超过一百万点")
    count = int(np.floor(intervals + 1e-10)) + 1
    x = low + step * np.arange(count)
    if abs(intervals - round(intervals)) < 1e-10:
        x[-1] = high
    if x[-1] > high or np.any(np.diff(x) <= 0):
        raise AnalysisError("invalid_step", "波数精度不足以表示指定网格")
    params = {"method": "linear", "step": step, "region": [low, high], "count": count,
              "actual_region": [low, float(x[-1])], "numpy": np.__version__}
    return s.derive(np.interp(x, s.x, s.y), op="resample", params=params, x=x)


def to_absorbance(s: Spectrum) -> Spectrum:
    """强度类型由调用方声明。保留大于 100% 的透过率对应的负吸光度。"""
    warnings = []
    if s.kind == "absorbance":
        signal = s.y
        formula = "A"
    elif s.kind in {"percent", "transmittance"}:
        if np.any(s.y <= 0):
            raise AnalysisError("nonpositive_transmittance", "非正透过率无法转换为吸光度")
        percent = s.kind == "percent"
        if np.any(s.y > (100 if percent else 1)):
            warnings.append("transmittance_out_of_range")
        formula = "-log10(%T/100)" if percent else "-log10(T)"
        # 百分数用对数恒等式避免极小正数除以 100 后下溢。
        signal = (2.0 if percent else 0.0) - np.log10(s.y)
    else:
        raise AnalysisError("intensity_kind_required", "请指定原始强度为吸光度、比例透过率或百分透过率")
    return s.derive(signal, op="absorbance", kind="absorbance",
                    params={"formula": formula, "numpy": np.__version__, "warnings": warnings})


def asls(s: Spectrum, *, lam=1e6, p=0.01, diff_order=2, max_iter=50, tol=1e-3) -> BaselineResult:
    """Whittaker AsLS。未收敛时只保留诊断，不输出可被误用的校正谱。"""
    import pybaselines
    from pybaselines.whittaker import asls as solve

    if s.kind != "absorbance":
        raise AnalysisError("absorbance_required", "AsLS 请使用吸光度谱，透过率请先显式换算")
    step = _spacing(s)
    lam, p, tol = (_number(v) for v in (lam, p, tol))
    diff_order = _integer(diff_order, 1, min(3, s.x.size - 1))
    max_iter = _integer(max_iter, 1, 10_000)
    if lam <= 0 or not 0 < p < 1 or tol <= 0:
        raise AnalysisError("invalid_baseline_parameters", "λ 与收敛容差须为正，p 须在 0 和 1 之间")
    options = dict(lam=lam, p=p, diff_order=diff_order, max_iter=max_iter, tol=tol)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            baseline, info = solve(s.y, x_data=s.x, **options)
            corrected = s.y - baseline
    except (ArithmeticError, ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
        raise AnalysisError("baseline_failed", "AsLS 求解失败，请检查采样点和参数") from exc
    history = info["tol_history"]
    if not history.size or not np.isfinite(history).all() or not np.isfinite(corrected).all():
        raise AnalysisError("baseline_failed", "AsLS 返回了无效的数值或收敛诊断")
    params = {**options, "step": step, "pybaselines": pybaselines.__version__,
              "iterations": int(history.size), "final_tolerance": float(history[-1]),
              "converged": bool(history[-1] <= tol)}
    diagnostics = {**params, "tol_history": history.tolist(), "weights": info["weights"].tolist()}
    if not params["converged"]:
        error = AnalysisError("baseline_not_converged", "AsLS 未收敛，已停止依赖本次校正的计算")
        error.diagnostics = diagnostics
        raise error
    return BaselineResult(
        s.derive(corrected, op="asls", params=params),
        s.derive(baseline, op="baseline", params=params),
        diagnostics,
    )


def _verify_sg_kernel(window: int, polyorder: int, order: int):
    """病态窗口可能直接产生近零核。用解析多项式矩检查中心滤波器。"""
    from scipy.signal import savgol_coeffs

    if window * (polyorder + 1) ** 2 > 10_000_000:
        raise AnalysisError("sg_size_limit", "SG 窗口与阶数的组合过大，请先缩小窗口或降低阶数")
    half = window // 2
    # 信号取 (i / half)^k。中心处第 d 阶导数乘 half^d 后仅 k=d 的值为 d!。
    u = np.arange(-half, half + 1, dtype=float) / half
    weights = savgol_coeffs(window, polyorder, deriv=order, use="dot") * half**order
    monomial = np.ones(window)
    for degree in range(polyorder + 1):
        expected = factorial(order) if degree == order else 0
        actual = float(weights @ monomial)
        if not isfinite(actual) or abs(actual - expected) > 1e-6:
            raise AnalysisError("sg_unstable", "当前窗口与阶数不能稳定复现多项式，请降低阶数或缩短窗口")
        monomial *= u


def _sg(s, window, polyorder, order):
    import scipy
    from scipy.signal import savgol_filter

    step = _spacing(s)
    window = _integer(window, 3, len(s.x))
    polyorder = _integer(polyorder, order, window - 1)
    if window % 2 == 0:
        raise AnalysisError("invalid_window", "对称 SG 窗口须为奇数")
    if s.kind not in {"absorbance", "normalized", "derivative1", "derivative2", "percent", "transmittance"}:
        raise AnalysisError("intensity_kind_required", "请先明确强度含义")
    kind = s.kind
    if order:
        if kind not in {"absorbance", "normalized"}:
            raise AnalysisError("derivative_input", "求导请选择吸光度或归一化曲线，直接指定所需导数阶数")
        kind = f"derivative{order}"
    params = {"method": "savitzky_golay", "window": window, "polyorder": polyorder,
              "order": order, "step": step, "mode": "interp", "scipy": scipy.__version__}
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            _verify_sg_kernel(window, polyorder, order)
            values = savgol_filter(s.y, window, polyorder, deriv=order, delta=step, mode="interp")
    except AnalysisError:
        raise
    except (ArithmeticError, ValueError, np.linalg.LinAlgError) as exc:
        raise AnalysisError("sg_failed", "SG 运算失败，请检查采样和窗口参数") from exc
    return s.derive(values, op="derivative" if order else "smooth", params=params, kind=kind)


def smooth(s: Spectrum, *, window=5, polyorder=2) -> Spectrum:
    return _sg(s, window, polyorder, 0)


def derivative(s: Spectrum, *, order=1, window=5, polyorder=2) -> Spectrum:
    return _sg(s, window, polyorder, _integer(order, 1, 2))

def _reference_height(s: Spectrum, region, minimum):
    from scipy.signal import find_peaks

    if region is None:
        raise AnalysisError("reference_required", "按峰归一化需要本条谱的参照峰区间")
    low, high = _region(s, region)
    peaks, _ = find_peaks(s.y)
    peaks = peaks[(s.x[peaks] > low) & (s.x[peaks] < high)]
    if not peaks.size:
        raise AnalysisError("reference_missing", "参照区间内无独立峰顶")
    if peaks.size > 1:
        raise AnalysisError("reference_ambiguous", "参照区间内有多个峰，请缩小范围")
    height = float(s.y[peaks[0]])
    if height <= minimum:
        raise AnalysisError("reference_too_weak", "参照峰过弱，不能用作归一化分母")
    return height, float(s.x[peaks[0]])


def normalize(s: Spectrum, *, method, region=None, min_reference=0) -> Spectrum:
    """生成新的归一化曲线，与绘图的临时缩放相互独立。"""
    if s.kind not in {"absorbance", "normalized"}:
        raise AnalysisError("absorbance_required", "按峰或吸光度归一化前请先选用吸光度曲线")
    if method not in ("minmax", "l2", "area", "reference"):
        raise AnalysisError("invalid_normalization", "归一化方法须为 minmax、l2、area 或 reference")
    if method not in ("area", "reference") and region is not None:
        raise AnalysisError("invalid_region", "区间仅适用于面积和参照峰归一化")
    minimum = _number(min_reference, minimum=0)
    offset = 0.0
    params = {"method": method, "numpy": np.__version__}
    if method == "minmax":
        offset = float(np.min(s.y))
        divisor = float(np.max(s.y)) - offset
    elif method == "l2":
        scale = float(np.max(np.abs(s.y)))
        divisor = float(np.linalg.norm(s.y / scale)) * scale if scale else 0.0
    elif method == "area":
        params["region"] = list(_region(s, region))
        divisor = integrate(s, region)
    else:
        divisor, center = _reference_height(s, region, minimum)
        params.update(region=list(_region(s, region)), position=center, min_reference=minimum)
    if not isfinite(divisor) or divisor <= 0:
        raise AnalysisError("invalid_normalization_divisor", "归一化分母须为有限正数，请检查曲线与区间")
    params.update(divisor=divisor, offset=offset)
    return s.derive((s.y - offset) / divisor, kind="normalized", op="normalize", params=params)


_OPERATIONS = {
    "absorbance": to_absorbance, "asls": asls, "resample": resample,
    "smooth": smooth, "derivative": derivative, "normalize": normalize,
}


def process(spectrum: Spectrum, steps: list[dict]) -> ProcessingResult:
    """依指定顺序执行，失败时异常带零起算的 step_index 和此前有效的 partial。"""
    result = ProcessingResult(spectrum)
    if not isinstance(steps, (tuple, list)):
        raise AnalysisError("invalid_steps", "请按顺序提供计算步骤列表")
    for index, step in enumerate(steps):
        try:
            if not isinstance(step, dict) or not isinstance(step.get("op"), str):
                raise AnalysisError("invalid_step", "每个计算步骤都需要 op 名称")
            if step["op"] == "baseline":
                from .baselines import baseline as operation
            else:
                operation = _OPERATIONS.get(step["op"])
            if operation is None:
                raise AnalysisError("unknown_operation", "不支持该光谱处理方法")
            options = {k: v for k, v in step.items() if k != "op"}
            try:
                signature(operation).bind(result.spectrum, **options)
            except TypeError as exc:
                raise AnalysisError("invalid_parameter", "步骤缺少必需参数或含不支持的参数") from exc
            output = operation(result.spectrum, **options)
            if isinstance(output, BaselineResult):
                result.baselines.append(output.baseline)
                result.diagnostics.append(output.diagnostics)
                result.warnings.extend(output.diagnostics.get("warnings", []))
                output = output.spectrum
            result.spectrum = output
            result.stages.append(output)
            result.warnings.extend(output.history[-1]["params"].get("warnings", []))
        except AnalysisError as exc:
            exc.step_index = index
            exc.partial = result
            raise
    return result
