"""One GhostXPS calculation inside a private SPS job. Never resolve project paths."""

from __future__ import annotations

import base64
import json
import re
import shutil
from pathlib import Path, PureWindowsPath

import numpy as np
from ghostxps import Analysis, Spectrum, XPSError, __version__, lookup, read

LIMIT = 100_000_000
EXTENSIONS = {".vms", ".npl", ".vgd", ".vgp"}


def require(condition, text):
    if not condition:
        raise XPSError("invalid_input", text)


def encode(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError("non-JSON value")


def companions(path, supplied):
    """Rebuild a VGP sibling tree only from individually granted input-N files."""
    import olefile
    from ghostxps.avantage import _references, _stream

    with olefile.OleFileIO(path, raise_defects=olefile.DEFECT_INCORRECT) as doc:
        refs = _references(_stream(doc, "Data Spaces/Contents", 4 << 20))
    seen = set()
    for ref, _ in refs:
        item = PureWindowsPath(ref)
        require(
            not item.anchor
            and len(item.parts) == 2
            and not re.search(r'[:\x00-\x1f*?"<>|]', ref)
            and item.parts[0].lower().endswith(".data")
            and item.suffix.lower() == ".vgd",
            "VGP 只接受同级 .DATA 内的 VGD 引用。",
        )
        key = item.name.casefold()
        require(
            key in supplied and key not in seen,
            "请一并选择每个配套 VGD，且文件名须唯一。",
        )
        seen.add(key)
        directory = path.parent / item.parts[0]
        directory.mkdir(exist_ok=True)
        shutil.copyfile(supplied[key], directory / item.name)
    require(seen == set(supplied), "VGP 批次含未被引用的文件，请另行追加。")


def load(files):
    require(
        isinstance(files, list) and 0 < len(files) <= 512, "请明确选择 XPS 专用文件。"
    )
    vgp = []
    inputs = []
    for i, name in enumerate(files):
        require(
            isinstance(name, str)
            and Path(name).name == name
            and "\\" not in name
            and Path(name).suffix.lower() in EXTENSIONS,
            "仅接受 XPS 的 VGD、VGP、VMS 或 NPL。",
        )
        src = Path(f"input-{i}")
        require(
            src.is_file() and not src.is_symlink() and 0 < src.stat().st_size <= LIMIT,
            "文件不可用或超过单次大小限制。",
        )
        dest = Path(f"spectrum-{i}" + Path(name).suffix.lower())
        src.rename(dest)
        inputs.append((i, dest))
        if dest.suffix == ".vgp":
            vgp.append((i, dest))
    if vgp:
        others = {
            files[i].casefold(): path for i, path in inputs if path.suffix == ".vgd"
        }
        require(
            len(vgp) == 1 and len(others) == len(inputs) - 1,
            "一次只选择一份 VGP 及其配套 VGD。",
        )
        companions(vgp[0][1], others)
        inputs = vgp
    rows = []
    for i, path in inputs:
        for s in read(path):
            rows.append(
                {
                    "file": i,
                    "raw": {
                        "id": s.id,
                        "x": s.x,
                        "y": s.y,
                        "label": s.label,
                        "energy": s.energy,
                        "unit": s.unit,
                        "meta": s.meta,
                    },
                }
            )
    require(rows, "没有可读的 XPS 谱。")
    return {"rows": rows}


def spectrum(item):
    raw = item["raw"]
    require(
        set(raw) == {"id", "label", "energy", "unit", "x", "y", "meta"}
        and re.fullmatch("[0-9a-f]{20}", raw["id"]),
        "谱标识无效。",
    )
    return Spectrum(**raw, shift=item.get("shift", 0))


def analysis(job, item, op, params):
    s = spectrum(item)
    require(isinstance(params, dict), "需要参数对象。")
    if op == "fit":
        require(len(params.get("peaks", [])) <= 100, "一次最多 100 个组分。")
    receipt = job.calculate(s, op, **params)
    # Keep the engine's local channel arrays inside the GUI, out of tool receipts.
    _, _, data = job._get(receipt["result_id"])
    curves = {
        k: data[k]
        for k in ("x", "background", "envelope", "components", "residual")
        if k in data
    }
    return {"record": receipt, "curves": curves}


def restore(job, item, key):
    """Attach a validated local result for comparison/plotting without fitting it again."""
    s = spectrum(item)
    saved = item.get("result")
    if not saved:
        rec = job.calculate(s, "inspect")
        return rec["result_id"]
    record, curves = saved["record"], saved["curves"]
    original = job.calculate(s, "inspect")
    require(
        all(
            record.get(k) == original[k]
            for k in (
                "engine",
                "spectrum_id",
                "signal_sha256",
                "energy",
                "unit",
                "offset_ev",
            )
        ),
        "输入已改变，请重新计算。",
    )
    values = dict(record)
    if record["operation"] == "fit":
        lo, hi = record["region"]
        mask = (s.axis >= lo) & (s.axis <= hi)
        axis = s.axis[mask]
        require(np.array_equal(axis, curves["x"]), "拟合能量轴不匹配。")

        def array(a):
            v = np.array(a, dtype=float)
            require(v.shape == axis.shape and np.isfinite(v).all(), "拟合曲线不完整。")
            return v

        values.update(
            x=axis,
            y=s.y[mask],
            components={k: array(v) for k, v in curves["components"].items()},
        )
        for k in ("background", "envelope", "residual"):
            values[k] = array(curves[k])
        require(
            np.allclose(values["envelope"] + values["residual"], values["y"]),
            "拟合残差与原谱不一致。",
        )
    job._records[key] = (record, s, values)
    return key


def execute(request):
    op, files = request["operation"], request["files"]
    # Preserve full float precision across JSON relays on both sides of the port.
    p = json.loads(request["params"]["payload"])
    cmd = p["cmd"]
    if op in ("import", "append") and cmd == "import":
        return load(files)
    require(not files, "非导入操作不接受外部文件。")
    if op == cmd == "reference":
        return lookup(**p["config"])
    with Analysis() as job:
        if cmd in ("fit", "survey", "quantify") and op in (
            cmd,
            "calibrate",
            "undo",
            "copy",
        ):
            return analysis(job, p["item"], cmd, p["config"])
        if cmd == "compare" and op in ("compare", "fit", "calibrate", "undo", "copy"):
            left, right = p["items"]
            a = restore(job, left, "first")
            b = restore(job, right, "second")
            result = job.compare(a, b, confirmed=p.get("confirmed", False))
            result["first"] = left["result"]["record"]["result_id"]
            result["second"] = right["result"]["record"]["result_id"]
            return result
        if op == cmd == "export":
            key = restore(job, p["item"], "current")
            require(p["format"] in ("json", "png"), "导出支持 JSON 或 PNG。")
            path = Path("result." + p["format"])
            job.export(key, path, plot=p["format"] == "png")
            return {"content": base64.b64encode(path.read_bytes()).decode("ascii")}
    raise XPSError("operation", "不支持的计算请求。")


def main():
    try:
        result = execute(json.loads(Path("request.json").read_bytes()))
        payload = json.dumps(
            result,
            default=encode,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        require(len(payload.encode()) <= LIMIT, "结果过大，请分批导入或缩小分析范围。")
        out = {"engine": __version__, "payload": payload}
    except XPSError as e:
        out = {"failure": {"code": e.code, "message": e.message}}
    except (
        KeyError,
        ValueError,
        OSError,
        TypeError,
        ArithmeticError,
        IndexError,
        AttributeError,
    ):
        out = {
            "failure": {
                "code": "invalid_input",
                "message": "请检查谱文件、参数类型、约束和单位。",
            }
        }
    Path("response.json").write_text(
        json.dumps(out, ensure_ascii=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
