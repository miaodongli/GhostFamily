"""One local, non-persistent analysis. Human-readable JSON never includes raw channels."""

import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import numpy as np

from . import API_VERSION, __version__
from .fitting import fit
from .model import Spectrum, XPSError
from .quantification import quantify, survey
from .readers import read
from .reference import lookup


def _hash(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, allow_nan=False, default=_scalar).encode()
    ).hexdigest()[:24]


def _scalar(value):
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError("JSON 仅支持标量结果，不允许测量数组")


def _info(s):
    fields = (
        "format",
        "ordinal",
        "block",
        "channel",
        "channels",
        "scan",
        "mode",
        "photon_ev",
        "pass_energy_ev",
        "dwell_s",
        "scans",
        "vgp_index",
        "vgp_total",
        "vgp_skipped",
        "file_sha256",
        "vgd_version",
        "technique_basis",
        "calibration_note",
        "resolution_ev",
        "warning",
        "axis_conversion",
        "acquisition_mode",
        "container",
    )
    return {
        "spectrum_id": s.id,
        "label": s.label,
        "energy": s.energy,
        "energy_unit": "eV",
        "unit": s.unit,
        "range_ev": [float(np.min(s.axis)), float(np.max(s.axis))],
        "direction": "descending" if s.axis[0] > s.axis[-1] else "ascending",
        "points": len(s.x),
        "offset_ev": s.shift,
        "meta": {k: s.meta[k] for k in fields if k in s.meta},
    }


def _summary(data):
    # Only the local result holds curves. Do not serialize unknown arrays.
    out = deepcopy(
        {
            k: v
            for k, v in data.items()
            if k not in {"x", "y", "background", "components", "envelope", "residual"}
        }
    )
    # A one-point endpoint average is an original channel.
    for row in [out, *out.get("lines", [])]:
        if "background_info" in row:
            for key in ("start", "end"):
                row["background_info"].pop(key, None)
    return out


class Analysis:
    """Results remain addressable until close. Native files are never changed."""

    def __init__(self):
        self._records = {}
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._closed = True
        self._records.clear()

    def _get(self, result_id):
        if result_id not in self._records:
            raise XPSError("result_missing", "本次分析中不存在该结果")
        return self._records[result_id]

    def result(self, result_id):
        return deepcopy(self._get(result_id)[0])

    def calculate(self, s: Spectrum, operation, *, calibration=None, **params):
        if self._closed:
            raise XPSError("closed", "分析已结束")
        h = sha256(s.x.tobytes() + s.y.tobytes() + repr((s.label, s.energy, s.unit)).encode())
        if not s.id:
            from dataclasses import replace

            s = replace(s, id=h.hexdigest()[:20])
        if calibration is not None:
            s = s.calibrate(**calibration)
        params = deepcopy(params)
        if operation == "inspect":
            if params:
                raise XPSError("parameters", "inspect 不接受额外参数")
            data = {"status": "inspected"}
        elif operation == "survey":
            data = survey(s, **params)
            if not s.shift and calibration is None:
                data["warnings"].append("未另作荷电校正，候选可能受能标偏移影响。请检查参照。")
        elif operation == "quantify":
            data = quantify(s, **params)
        elif operation == "fit":
            draft = params.get("mode") == "preview"
            opts = {**params, "mode": "fixed"} if draft else params
            data = fit(s.axis, s.y, axis=s.energy, **opts)
            if draft:
                data = {
                    k: data[k]
                    for k in (
                        "x",
                        "y",
                        "background",
                        "envelope",
                        "components",
                        "residual",
                        "region",
                    )
                }
                data.update(mode="preview", status="draft")
            else:
                data.update(
                    area_unit=s.unit + " eV",
                    fraction_basis="full_model_area",
                    assignment="review_required",
                )
        else:
            raise XPSError("operation", "未知科学操作")
        header = dict(
            api=API_VERSION,
            engine=__version__,
            operation=operation,
            **_info(s),
            calibration=calibration,
            parameters=params,
        )
        header["signal_sha256"] = h.hexdigest()
        rid = _hash(header)
        record = {**header, "result_id": rid, **_summary(data)}
        # Commit only after validation, evaluation and receipt conversion all finish.
        receipt = json.loads(json.dumps(record, allow_nan=False, default=_scalar))
        self._records[rid] = (receipt, s, data)
        return deepcopy(receipt)

    def compare(self, first, second, *, confirmed=False):
        a, sa, da = self._get(first)
        b, sb, db = self._get(second)
        if (
            a["operation"] != "fit"
            or b["operation"] != "fit"
            or any(r["status"] not in ("fixed", "converged") for r in (a, b))
        ):
            raise XPSError("not_comparable", "请选择成功的正式拟合")
        if sa.energy != sb.energy or sa.unit != sb.unit or a["region"] != b["region"]:
            raise XPSError("not_comparable", "谱区、能量类型或强度单位不一致")
        different = sa.id != sb.id or a["signal_sha256"] != b["signal_sha256"]
        if different:
            if confirmed is not True:
                raise XPSError("review_required", "请先核对采集条件、组分对应和归属")
            for key in ("photon_ev", "pass_energy_ev", "resolution_ev", "dwell_s", "scans"):
                if key in ("dwell_s", "scans") and sa.unit != "counts":
                    continue
                va, vb = sa.meta.get(key), sb.meta.get(key)
                if va != vb:
                    raise XPSError("not_comparable", f"采集条件 {key} 不一致")
        arows = {r["id"]: r for r in a["peaks"]}
        brows = {r["id"]: r for r in b["peaks"]}
        if arows.keys() != brows.keys() or any(
            arows[k].get("group") != brows[k].get("group") for k in arows
        ):
            raise XPSError("groups", "组分映射或分组不一致")
        if any(r["fraction"] is None for r in [*arows.values(), *brows.values()]):
            raise XPSError("denominator", "组分总面积无效")
        result = {
            "first": first,
            "second": second,
            "direction": "second_minus_first",
            "comparison": "samples" if different else "settings",
            "delta": {
                k: {f: brows[k][f] - a[f] for f in ("center", "fwhm", "area", "fraction")}
                for k, a in arows.items()
            },
        }
        if da["group_fractions"].keys() != db["group_fractions"].keys():
            raise XPSError("groups", "分组不一致")
        if da["group_fractions"] and confirmed is True:
            result["delta_groups"] = {
                k: db["group_fractions"][k] - v for k, v in da["group_fractions"].items()
            }
        return result

    def export(self, result_id, path, *, plot=False):
        """Save a PNG or derived JSON only when explicitly requested; never overwrite."""
        from .output import save

        save(*self._get(result_id), Path(path), plot=plot)


def _error(exc):
    if isinstance(exc, XPSError):
        return {"code": exc.code, "message": exc.message}
    if isinstance(exc, OSError):
        return {"code": "io", "message": exc.strerror or "文件读写失败"}
    return {"code": "parameters", "message": "参数结构、字段或类型不正确"}


def analyze(
    operation,
    files=(),
    *,
    select=None,
    calibration=None,
    offsets=None,
    output=None,
    plot=None,
    compare=False,
    **params,
):
    """Scientific interface v1. select is a list of one-based indices per file."""
    if operation == "reference":
        if (
            files
            or any(v is not None for v in (select, calibration, offsets, output, plot))
            or compare
        ):
            raise XPSError("parameters", "参考查询不打开样品")
        return dict(api=API_VERSION, engine=__version__, **lookup(**params))
    if isinstance(files, (str, Path)):
        files = [files]
    if not files or operation not in {"inspect", "fit", "survey", "quantify"}:
        raise XPSError("input", "指定操作和至少一个专用光谱文件")
    if select is not None and (
        not select
        or any(type(i) != int or i < 1 for i in select)
        or len(select) != len(set(select))
    ):
        raise XPSError("select", "谱序号从 1 开始，不可重复")
    if offsets is not None and (calibration is not None or len(offsets) != len(files)):
        raise XPSError("calibration", "offsets 须与文件一一对应，且不与统一校正同时指定")
    if compare and operation != "fit":
        raise XPSError("parameters", "比较仅适用于拟合")
    if type(compare) != bool:
        raise XPSError("parameters", "compare 必须是布尔值")
    records, errors, comparisons = [], [], []
    modes = (
        ("fixed", "optimize") if operation == "fit" and params.get("mode") == "both" else (None,)
    )
    caught = (XPSError, TypeError, ValueError, KeyError, OSError, OverflowError)
    with Analysis() as job:
        pairs = {}
        for n, path in enumerate(files, 1):
            try:
                spectra = read(path)
            except caught as e:
                errors.append(dict(file=n, **_error(e)))
                continue
            for j in select or range(1, len(spectra) + 1):
                if j > len(spectra):
                    errors.append(
                        {"file": n, "index": j, "code": "select", "message": "无对应采集"}
                    )
                    continue
                for mode in modes:
                    try:
                        opts = {**params, "mode": mode} if mode else params
                        cal = calibration if offsets is None else {"offset": offsets[n - 1]}
                        r = job.calculate(spectra[j - 1], operation, calibration=cal, **opts)
                        records.append(dict(file=n, index=j, **r))
                        if r["status"] == "not_converged":
                            errors.append(
                                {
                                    "file": n,
                                    "index": j,
                                    "code": "not_converged",
                                    "message": "优化未收敛",
                                }
                            )
                            continue
                        if operation == "fit" and r["status"] != "draft":
                            rid = r["result_id"]
                            if mode:
                                key = (n, j)
                                if key in pairs:
                                    comparisons.append(job.compare(pairs[key], rid))
                                pairs[key] = rid
                            if compare:
                                key = r["mode"]
                                if key in pairs:
                                    comparisons.append(job.compare(pairs[key], rid, confirmed=True))
                                else:
                                    pairs[key] = rid
                    except caught as e:
                        errors.append(dict(file=n, index=j, mode=mode, **_error(e)))

        def persist(path, as_plot):
            path = Path(path)
            if not records:
                return
            if path.is_dir():
                for r in records:
                    target = path / (
                        f"{r['file']}-{r['index']}-{r['result_id']}"
                        + (".png" if as_plot else ".json")
                    )
                    job.export(r["result_id"], target, plot=as_plot)
            elif len(records) == 1:
                job.export(records[0]["result_id"], path, plot=as_plot)
            else:
                raise XPSError("export_directory", "多结果导出请指定已有目录")

        for path, as_plot in ((output, False), (plot, True)):
            if path is not None:
                try:
                    persist(path, as_plot)
                except caught as e:
                    errors.append(_error(e))
    return {
        "api": API_VERSION,
        "engine": __version__,
        "ok": not errors,
        "results": records,
        "comparisons": comparisons,
        "errors": errors,
    }
