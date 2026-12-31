"""独立 VAMAS 样例。核对 CLI、worker 和导出，拒绝通用表格输入。"""
import base64
import json
import math
from pathlib import Path
import runpy


def gui_case(work):
    samples = runpy.run_path(str(Path(__file__).with_name("synthetic.py")))
    path = work / "合成 试样.vms"
    samples["vamas"](path)
    return {"name": path.name, "text": path.read_text(encoding="utf-8"), "params": {},
            "read": "inspect", "query": {}}


def verify(ctx):
    samples = runpy.run_path(str(Path(__file__).with_name("synthetic.py")))
    path = ctx.work / "generated.vms"
    samples["vamas"](path)
    cfg = samples["CONFIG"]

    def worker(operation, files=None, **kwargs):
        return ctx.worker({
            "operation": operation,
            "files": [path.name] if files else [],
            "params": {"payload": json.dumps({"cmd": operation, **kwargs})},
        }, files or [])

    item = json.loads(worker("import", [path.read_bytes()])["payload"])["rows"][0]
    assert len(item["raw"]["x"]) == 481
    fit = json.loads(worker("fit", item=item, config=cfg)["payload"])
    record = fit["record"]
    positions = [p["center"] for p in record["peaks"]]
    assert record["status"] == "converged"
    assert all(abs(a - b) < .001 for a, b in zip(positions, [284.75, 286.85], strict=True))
    assert math.isclose(record["rmse"], 0.14621792542632764, rel_tol=1e-7)
    ctx.observations.update(positions=positions, rmse=record["rmse"])
    if not ctx.standalone:
        assert ctx.worker({"operation": "import", "files": [path.name],
                           "params": {"payload": '{"cmd":"import"}'}})["failure"]
        assert worker("unknown")["failure"]["code"] == "operation"
        # 界面执行 0.5 eV 荷电校正后，会把拟合区间和初始峰位平移相同的量。
        shift = 0.5
        moved = {**cfg, "region": [v + shift for v in cfg["region"]],
                 "peaks": [{**p, "center": p["center"] + shift} for p in cfg["peaks"]]}
        params = {"payload": json.dumps({"cmd": "fit", "item": {**item, "shift": shift}, "config": moved})}
        calibrated = json.loads(ctx.worker({"operation": "calibrate", "params": params})["payload"])["record"]
        assert calibrated["offset_ev"] == shift and calibrated["status"] == "converged"
        assert all(abs(p["center"] - base - shift) < .001
                   for p, base in zip(calibrated["peaks"], positions, strict=True))
        ctx.observations.update(offset=calibrated["offset_ev"])
    failed = worker("fit", item=item, config={**cfg, "max_nfev": 1})
    diagnostic = json.loads(failed["payload"])["record"]
    assert diagnostic["status"] == "not_converged"
    assert not diagnostic["optimizer"]["converged"]
    assert any("not_converged" in w for w in diagnostic["warnings"])
    refs = json.loads(worker("reference", config={"element": "C", "line": "1s"})["payload"])
    assert refs["rows"]
    ctx.observations.update(reference=True, nonConvergence=diagnostic["status"])
    for fmt in ("json", "png"):
        exported = worker("export", item={**item, "result": fit}, format=fmt)
        data = base64.b64decode(json.loads(exported["payload"])["content"])
        if fmt == "json":
            assert json.loads(data)["peaks"] == record["peaks"]
        else:
            assert data.startswith(b"\x89PNG") and b"IEND" in data[-12:]
    if ctx.standalone:
        reply = json.loads(ctx.cli("fit", path.name, "--params", "-", params=cfg))
        assert reply["results"][0]["peaks"] == record["peaks"]
        assert reply["results"][0]["rmse"] == record["rmse"]
        (ctx.work / "bad.csv").write_bytes(b"x,y\n1,2\n")
        err = json.loads(ctx.cli("inspect", "bad.csv", ok=False))
        assert err["errors"][0]["code"] == "unsupported_format"
