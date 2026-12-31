"""SPS v1 worker for the local GhostFTIR engine. The working directory is private to one job."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import numpy as np
from ghostftir import __version__
from ghostftir.application import run_job, _compare
from ghostftir.core import AnalysisError, Spectrum
from ghostftir.export import export_bytes
from ghostftir.readers import read_spectra


def encode(value):
    if isinstance(value, Spectrum):
        return dict(x=value.x.tolist(), y=value.y.tolist(), unit=value.kind,
                    id=value.name, meta=value.meta, history=value.history)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(type(value))


def spectrum(data):
    return Spectrum(data["x"], data["y"], data["unit"], data["id"],
                    data.get("meta", {}), tuple(data.get("history", [])))


def label(n):
    result = ""
    while n:
        n, mod = divmod(n - 1, 26)
        result = chr(mod + 65) + result
    return result


def check(out):
    if out["errors"]:
        error = out["errors"][0]
        raise AnalysisError(error["code"], f"{error['sample']} · {error['message']}")
    return out


def parse(files, params):
    if not files or params.get("kind") not in ("absorbance", "percent", "transmittance"):
        raise AnalysisError("missing_unit", "选择原件并明确输入强度单位。")
    rows = []
    for index, name in enumerate(files):
        suffix = Path(name).suffix.lower()
        if len(suffix) > 32 or not suffix[1:].isalnum():
            raise AnalysisError("unsupported_format", "请核对原件的扩展名。")
        path = Path(f"sample-{index}{suffix}")
        Path(f"input-{index}").rename(path)
        options = params.get("read", {})
        if not isinstance(options, dict) or set(options) - {"layout", "sheets", "columns", "rows", "block"}:
            raise AnalysisError("invalid_selection", "光谱读取条件无效。")
        results = read_spectra(path, kind=params["kind"], **options)
        for i, value in enumerate(results, 1):
            key = label(len(rows)+1)
            raw = encode(value)
            raw["id"] = key
            rows.append({"raw": raw, "file": index, "part": i, "parts": len(results)})
    return {"rows": rows}


def analyze(params):
    raw = spectrum(params["raw"])
    name = raw.name
    job = {"inputs": [{"id": name, "from": {"version": 1, "sample": name, "stage": 0}}]}
    cfg = params["config"]
    if "steps" in cfg:
        job["steps"] = cfg["steps"]
    if "peaks" in cfg:
        job["peaks"] = cfg["peaks"]
    if "fit" in cfg:
        job["fit"] = {"config": cfg["fit"]}
    if "bands" in cfg:
        job["bands"] = cfg["bands"]
    # The engine's native stage reference preserves the original binary values
    # and source metadata without round-tripping through a formatted CSV.
    prior = {"samples": {name: {"raw": raw, "spectrum": raw, "stages": []}}}
    out = check(run_job(job, prior=lambda _: prior))
    row = out["samples"][name]
    return {"sample": {"curve": row["spectrum"], "warnings": row["warnings"],
                       "peaks": row["peaks"], "bands": row["bands"], "fit": row.get("fit"),
                       "baselines": row["baselines"], "config": cfg}}


def restore(params):
    out = {"engine": __version__, "samples": {}, "errors": [],
           "comparisons": [], "differences": []}
    for item in params["samples"]:
        raw = spectrum(item["raw"])
        a = item.get("analysis")
        current = spectrum(a["curve"]) if a else raw
        row = {"raw": raw, "spectrum": current, "peaks": [], "bands": [],
               "baselines": [], "stages": [], "warnings": []}
        if a:
            row.update(peaks=a["peaks"], bands=a["bands"], warnings=a["warnings"],
                       baselines=[spectrum(x) for x in a["baselines"]])
            if "peaks" in a["config"]:
                row["detected"] = current
            if a.get("fit"):
                row["fit"] = a["fit"]
        out["samples"][raw.name] = row
    return out


def execute(request):
    op = request["operation"]
    p = request["params"]
    if op in {"import", "append"}:
        return parse(request["files"], p)
    if op in {"peaks", "process", "fit", "bands", "compare"} and p.get("raw"):
        return analyze(p)
    if op in {"compare", "peaks", "process", "fit", "bands"} and "options" in p:
        out = restore(p)
        # Reuse the same comparison as run_job, on the committed samples. No
        # extra detection and no independent reimplementation of matching.
        _compare(out, p["options"], list(out["samples"]))
        check(out)
        return {"comparisons": out["comparisons"], "differences": out["differences"]}
    if op == "export":
        out = restore(p)
        out["comparisons"] = p.get("comparisons", [])
        out["differences"] = [spectrum(d) for d in p.get("differences", [])]
        fmt = p["format"]
        if fmt not in ("png", "csv", "xlsx"):
            raise AnalysisError("invalid_export", "可导出 PNG、CSV 或 XLSX。")
        options = {"view": p["view"], "region": p.get("region")} if fmt == "png" else {"table": p["table"]}
        return {"content": base64.b64encode(export_bytes(out, fmt, **options)).decode("ascii")}
    raise AnalysisError("invalid_operation", "请使用 GhostFTIR 声明的操作。")


def main():
    try:
        request = json.loads(Path("request.json").read_bytes())
        result = {"engine": __version__, **execute(request)}
        payload = json.dumps(result, allow_nan=False, default=encode, separators=(",", ":"))
    except AnalysisError as exc:
        payload = json.dumps({"error": exc.message, "code": exc.code})
    except OSError as exc:
        payload = json.dumps({"error": "作业文件读写失败，请核对输入和输出。", "code": "job_io",
                              "errno": exc.errno})
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
        payload = json.dumps({"error": "数据、配置或输出无效，请核对参数及输入格式。"})
    Path("response.json").write_text(payload, encoding="utf-8")


if __name__ == "__main__":
    # openpyxl constructs MimeTypes on import. CPython 3.11 probes knownfiles
    # even on the first init([]). This one-shot worker needs no host MIME files.
    import mimetypes
    mimetypes.knownfiles.clear()
    main()
