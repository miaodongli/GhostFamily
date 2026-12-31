"""离线成品验收。只使用数学函数和五条合成谱。"""
import base64
import csv
from io import BytesIO
import json
import math
from pathlib import Path
import runpy
import zipfile

AREAS = [4.515084576712897, 6.1730562976104535, 7.282110622404961,
         3.696718559586293, 7.384018308737211, 8.439298329871738]


def gui_case(work):
    x = list(range(400, 4001, 2))
    y = [.1 + .6 * math.exp(-((v - 1738) / 15)**2)
         + .4 * math.exp(-((v - 1512) / 22)**2) for v in x]
    signal = "Wavenumber,Absorbance\n" + "".join(f"{v},{h}\n" for v, h in zip(x, y))
    return {"name": "合成 样品.csv", "text": signal, "params": {"kind": "absorbance"},
            "read": "read", "query": {"section": "summary"}}


def check_five(ctx, job, directory):
    names = [i["path"] for i in job["inputs"]]
    response = ctx.worker({"operation": "import", "files": names, "params": {"kind": "absorbance"}},
                          [(directory / name).read_bytes() for name in names])
    rows = response["rows"]
    assert [r["raw"]["id"] for r in rows] == list("ABCDE")
    samples, areas = [], []
    for row in rows:
        raw = row["raw"]
        cfg = {k: job[k] for k in ("steps", "peaks", "bands")}
        if raw["id"] in job["fit"]["samples"]:
            cfg["fit"] = job["fit"]["config"]
        result = ctx.worker({"operation": "fit" if "fit" in cfg else "process",
                             "params": {"raw": raw, "config": cfg}})["sample"]
        assert result["baselines"] and result["bands"] and result["peaks"]
        if "fit" in cfg:
            areas.extend(peak["area"] for peak in result["fit"]["peaks"])
        samples.append({"raw": raw, "analysis": result})
    assert all(math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-9) for a, b in zip(areas, AREAS, strict=True))
    compared = ctx.worker({"operation": "compare", "params": {"samples": samples, "options": job["compare"]}})
    assert len(compared["differences"]) == 4
    assert {r["target"] for r in compared["comparisons"] if r["reference"] == "A"} == set("BCDE")
    ctx.observations.update(areas=areas, differences=len(compared["differences"]))


def verify(ctx):
    generate = Path(__file__).resolve().parents[2] / "examples/five_spectra.py"
    directory = ctx.work / "demo"
    job = runpy.run_path(str(generate))["make_demo"](directory)
    if ctx.standalone:
        task = json.loads(ctx.cli("start"))["task"]
        try:
            result = json.loads(ctx.cli("run", "demo/job.json", "--task", task))
            assert result["status"] == "ok"
            args = ["export", task, "--table", "areas", "--sample", "C", "--sample", "D",
                    "-o", "areas.csv"]
            assert json.loads(ctx.cli(*args))["saved"]
            out = ctx.work / "areas.csv"
            before = out.read_bytes()
            assert json.loads(ctx.cli(*args, ok=False))["code"] == "output_exists"
            assert out.read_bytes() == before
            with out.open(encoding="utf-8-sig") as fp:
                areas = [float(row["area"]) for row in csv.DictReader(fp)]
            assert all(math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-9)
                       for a, b in zip(areas, AREAS, strict=True))
            ctx.observations["areas"] = areas
        finally:
            assert json.loads(ctx.cli("end", task))["status"] == "ended"
    else:
        check_five(ctx, job, directory)
    demo = gui_case(ctx.work)
    request = {"operation": "import", "files": [demo["name"]], "params": demo["params"]}
    imported = ctx.worker(request, [demo["text"].encode()])
    raw = imported["rows"][0]["raw"]
    pairs = [list(map(float, line.split(","))) for line in demo["text"].splitlines()[1:]]
    assert raw["x"] == [x for x, _ in pairs] and raw["y"] == [y for _, y in pairs]
    peaks = ctx.worker({"operation": "peaks", "params": {
        "raw": raw, "config": {"peaks": {"min_spacing": 20}}}})["sample"]
    positions = sorted(p["position"] for p in peaks["peaks"] if p["selected"])
    assert positions == [1512, 1738]
    ctx.observations["positions"] = positions
    for fmt in ["png", "csv", "xlsx"]:
        params = {"samples": [{"raw": raw, "analysis": peaks}], "format": fmt,
                  "table": "peaks", "view": "raw"}
        reply = ctx.worker({"operation": "export", "params": params})
        assert "content" in reply, (fmt, reply.get("code", "invalid_export_response"), reply.get("errno"))
        data = base64.b64decode(reply["content"], validate=True)
        if fmt == "xlsx":
            with zipfile.ZipFile(BytesIO(data)) as z:
                assert z.testzip() is None and b"1738" in z.read("xl/worksheets/sheet1.xml")
        elif fmt == "png":
            assert data.startswith(b"\x89PNG") and b"IEND" in data[-12:]
        else:
            assert b"1512" in data and b"1738" in data
    assert ctx.worker({"operation": "unknown", "params": {}})["code"] == "invalid_operation"
    if not ctx.standalone:
        assert ctx.worker(request)["error"]
