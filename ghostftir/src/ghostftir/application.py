"""Local analysis workflow. No command parsing, graphics, or host messages."""
from __future__ import annotations

from dataclasses import replace
from math import isfinite
from pathlib import Path
from functools import lru_cache

from . import __version__
from .core import AnalysisError
from .comparison import difference, incompatibility, sample_pairs
from .processing import process
from .readers import read_spectra


def _keys(obj, allowed):
    if not isinstance(obj, dict) or obj.keys() - set(allowed.split()):
        raise AnalysisError("invalid_option", "配置包含未知选项或结构错误")


def stage(row, index=None):
    if index is None:
        return row["spectrum"]
    if type(index) is not int or index < 0 or index > len(row["stages"]):
        raise AnalysisError("invalid_stage", "步骤编号超出范围，原谱编号为 0")
    return row["raw"] if index == 0 else row["stages"][index - 1]


def _load(spec, base, prior):
    _keys(spec, "path id read from steps resolution_cm1 acquisition")
    if ("from" in spec) == ("path" in spec):
        raise AnalysisError("invalid_source", "每个输入请选择文件或本任务的已有版本")
    if "from" in spec:
        ref = spec["from"]
        _keys(ref, "version sample stage")
        if prior is None or "version" not in ref or "read" in spec:
            raise AnalysisError("invalid_source", "引用版本需要当前任务和版本号")
        old = prior(ref["version"])
        source = old["samples"].get(ref.get("sample"))
        if not source or (source.get("blocked") and ref.get("stage") is None):
            raise AnalysisError("missing_sample", "该版本没有可用的指定结果")
        return [(stage(source, ref.get("stage")), source.get("original", source["raw"]))]
    options = spec.get("read", {})
    _keys(options, "kind layout sheets columns rows block restricted")
    return [(s, None) for s in read_spectra(base / spec["path"], **options)]


def _id(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 120 or not name.isprintable():
        raise AnalysisError("invalid_id", "样品编号须为 1 到 120 个可打印字符")
    return name


def _failure(out, name, operation, exc):
    out["errors"].append({"sample": name, "operation": operation, "code": exc.code,
                          "message": exc.message})


def _baseline_input(row, spectrum):
    """Only use a directly preceding, aligned absorbance trace as evidence."""
    for i, stage_curve in enumerate(row["stages"]):
        if stage_curve is spectrum and spectrum.history[-1]["op"] in ("asls", "baseline"):
            return stage(row, i)
    return None


def _pick(row, spectrum, options):
    common = "prominence min_spacing region limit polarity"
    _keys(options, common + " method min_snr min_width_cm1 max_width_cm1 noise_window_cm1")
    params = options.copy()
    method = params.pop("method", "auto")
    if method == "legacy":
        from .peaks import detect_peaks
        _keys(params, common)
        return detect_peaks(spectrum, **params)
    if method != "auto":
        raise AnalysisError("invalid_peak_method", "寻峰方法应为 auto 或 legacy")
    from .detection import detect
    return detect(spectrum, before_baseline=_baseline_input(row, spectrum), **params)


def _measure(out, name, row, job, selected_fit):
    from . import peaks
    if "peaks" in job or "compare" in job or job.get("bands"):
        try:
            options = job.get("peaks", {})
            detection = stage(row, job.get("detect_stage"))
            row["peaks"] = _pick(row, detection, options)
            row["detected"] = detection
            row["warnings"].extend(peaks.peak_qc(detection, row["peaks"]))
        except AnalysisError as exc:
            _failure(out, name, "peaks", exc)
    for i, band in enumerate(job.get("bands", [])):
        try:
            _keys(band, "region reference min_reference baseline_windows reference_windows")
            if "region" not in band:
                raise AnalysisError("invalid_region", "积分需要波数范围")
            if "detected" not in row:
                raise AnalysisError("missing_detection", "寻峰失败，无法引用峰表")
            # Never sample heights on a derivative curve. If localization was
            # performed on another stage, keep the quantitative peak list separate.
            if row["detected"] is row["spectrum"]:
                candidates = row["peaks"]
            else:
                if "measurement_peaks" not in row:
                    row["measurement_peaks"] = _pick(row, row["spectrum"], {})
                candidates = row["measurement_peaks"]
            value = peaks.measure(row["spectrum"], candidates=candidates, **band)
            value["peak_source"] = "detected" if candidates is row["peaks"] else "measurement"
            row["bands"].append({**value, "band": i + 1})
            if value.get("reason"):
                row["warnings"].append(value["reason"])
        except AnalysisError as exc:
            _failure(out, name, "band", exc)
    if selected_fit is not None:
        from .fitting import fit_spectrum
        try:
            row["fit"] = fit_spectrum(row["spectrum"], selected_fit)
            row["warnings"].extend(row["fit"]["issues"])
        except AnalysisError as exc:
            _failure(out, name, "fit", exc)
            row["fit_failure"] = exc.code


def _analyze(out, spec, spectrum, job, config):
    name = spectrum.name
    row = {"raw": spectrum, "peaks": [], "bands": [], "warnings": []}
    out["samples"][name] = row
    fit = job.get("fit", {})
    selected = config if name in fit.get("samples", [name]) else None
    defaults = []
    if "peaks" in job or job.get("bands") or "compare" in job or selected is not None:
        if not spectrum.history:
            defaults = [{"op": "absorbance"}, {"op": "baseline"}]
    try:
        result = process(spectrum, spec.get("steps", job.get("steps", defaults)))
    except AnalysisError as exc:
        _failure(out, name, "processing", exc)
        row["blocked"] = exc.code
        row["step_index"] = getattr(exc, "step_index", None)
        row["failure_diagnostics"] = getattr(exc, "diagnostics", None)
        result = getattr(exc, "partial", None)
        if result is None:
            row.update(stages=[], baselines=[])
            return
    row.update(stages=result.stages, baselines=result.baselines,
               diagnostics=result.diagnostics, warnings=result.warnings)
    if "blocked" in row:
        return
    try:
        row["spectrum"] = stage(row, job.get("measure_stage", len(row["stages"])))
        _measure(out, name, row, job, selected)
    except AnalysisError as exc:
        if "spectrum" not in row:
            row["blocked"] = exc.code
        _failure(out, name, "measure", exc)


def _compare(out, config, order):
    from .peaks import compare_peaks

    _keys(config, "mode reference pairs tolerance comparable difference")
    samples = out["samples"]
    can_compare = config.get("comparable", False)
    if type(can_compare) is not bool:
        raise AnalysisError("invalid_comparability", "请明确是否具有可比性")
    pairs = sample_pairs(order, mode=config.get("mode", "reference"),
                         reference=config.get("reference"), pairs=config.get("pairs"))
    for b, a in pairs:
        br, ar = samples.get(b), samples.get(a)
        if not br or not ar or br.get("blocked") or ar.get("blocked"):
            _failure(out, [b, a], "compare", AnalysisError("blocked_input", "指定样品读取或处理失败"))
            continue
        target, ref = br["spectrum"], ar["spectrum"]
        reason = incompatibility(target, ref)
        pair = {"target": b, "reference": a}
        for source in ("peaks", "bands"):
            if source == "peaks" and ("detected" not in br or "detected" not in ar):
                continue
            if not (br[source] or ar[source]):
                continue
            # Derivative extrema can locate a feature, but do not measure absorbance.
            units_ok = source == "bands" or (
                br.get("detected") is target and ar.get("detected") is ref)
            matches = compare_peaks(br[source], ar[source],
                                    tolerance=config.get("tolerance", 5.0),
                                    comparable=can_compare and reason is None and units_ok)
            for match in matches:
                out["comparisons"].append({**pair, "source": source, **match,
                    "conditions": reason or ("location_only" if not units_ok else
                                              "confirmed" if can_compare else "unconfirmed")})
        if "difference" in config:
            options = config["difference"]
            _keys(options, "region interpolate k")
            try:
                diff = difference(target, ref, **options)
                diff.meta["comparability"] = "confirmed" if can_compare else "unconfirmed"
                out["differences"].append(diff)
            except AnalysisError as exc:
                _failure(out, [b, a], "difference", exc)


def run_job(job, *, base=Path("."), prior=None):
    """Run only explicitly supplied local files or results. No directory discovery."""
    _keys(job, "inputs steps peaks bands detect_stage measure_stage compare fit")
    if not isinstance(job.get("inputs"), list) or not job["inputs"]:
        raise AnalysisError("missing_inputs", "至少指定一个输入")
    out = {"engine": __version__, "samples": {}, "comparisons": [],
           "differences": [], "errors": []}
    if not isinstance(job.get("bands", []), list):
        raise AnalysisError("invalid_bands", "波段测量需要区间列表")
    base = Path(base)
    prior = lru_cache(maxsize=2)(prior) if prior else None
    config = None
    if "fit" in job:
        fit = job["fit"]
        _keys(fit, "samples config template")
        if ("config" in fit) == ("template" in fit):
            raise AnalysisError("invalid_fit", "请指定拟合条件或一份模板表")
        if "template" in fit:
            from .templates import read_template
            config = read_template(base / fit["template"])
        else:
            config = fit["config"]
        if not isinstance(config, dict) or ("samples" in fit and
                (not isinstance(fit["samples"], list) or not fit["samples"])):
            raise AnalysisError("invalid_fit", "请指定有效的拟合参数和样品")
    # Retain failed input positions. Sequential comparison must never bridge a gap.
    order = {}
    for i, spec in enumerate(job["inputs"], 1):
        if isinstance(spec, (str, Path)):
            spec = {"path": spec}
        _keys(spec, "path id read from steps resolution_cm1 acquisition")
        prefix = _id(spec.get("id", f"S{i}"))
        if prefix in order:
            raise AnalysisError("duplicate_sample", "样品编号重复")
        try:
            spectra = _load(spec, base, prior)
        except AnalysisError as exc:
            order[prefix] = None
            _failure(out, prefix, "read", exc)
            continue
        for j, (raw, original) in enumerate(spectra, 1):
            name = prefix if len(spectra) == 1 else f"{prefix}.{j}"
            if name in order:
                raise AnalysisError("duplicate_sample", "样品编号重复")
            order[name] = None
            metadata = dict(raw.meta)
            for key in ("resolution_cm1", "acquisition"):
                if key in spec:
                    metadata[key] = spec[key]
            if "from" in spec:
                metadata["parent"] = spec["from"]
            if "resolution_cm1" in metadata:
                resolution = metadata["resolution_cm1"]
                if (type(resolution) not in (int, float) or
                        not isfinite(resolution) or resolution <= 0):
                    raise AnalysisError("invalid_resolution", "分辨率必须为正数")
            _analyze(out, spec, replace(raw, name=name, meta=metadata), job, config)
            if original is not None:
                out["samples"][name]["original"] = replace(original, name=name)
            if config and name in job["fit"].get("samples", [name]) and out["samples"][name].get("blocked"):
                out["samples"][name]["fit_failure"] = out["samples"][name]["blocked"]
    if not out["samples"]:
        err = out["errors"][0]
        raise AnalysisError(err["code"], "没有可用的输入光谱。" + err["message"])
    for name in job.get("fit", {}).get("samples", []):
        if name not in out["samples"]:
            _failure(out, name, "fit", AnalysisError("missing_sample", "未找到指定样品"))
    if "compare" in job:
        try:
            _compare(out, job["compare"], order)
        except AnalysisError as exc:
            _failure(out, None, "compare", exc)
    return out
