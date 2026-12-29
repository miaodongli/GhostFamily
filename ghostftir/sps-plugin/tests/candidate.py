"""离线成品验收。只使用数学函数和五条合成谱。"""
import base64
import csv
from io import BytesIO
import json
import math
from pathlib import Path
import runpy
import zipfile


def verify(ctx):
    if ctx.standalone:
        generate = Path(__file__).resolve().parents[2] / "examples/five_spectra.py"
        runpy.run_path(str(generate))["make_demo"](ctx.work / "demo")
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
            expected = [4.515084576712897, 6.1730562976104535, 7.282110622404961,
                        3.696718559586293, 7.384018308737211, 8.439298329871738]
            assert all(math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-9)
                       for a, b in zip(areas, expected, strict=True))
            ctx.observations["areas"] = areas
        finally:
            assert json.loads(ctx.cli("end", task))["status"] == "ended"
    x = list(range(400, 4001, 2))
    y = [.1 + .6 * math.exp(-((v - 1738) / 15)**2)
         + .4 * math.exp(-((v - 1512) / 22)**2) for v in x]
    content = ("Wavenumber,Absorbance\n" + "".join(f"{v},{h}\n" for v, h in zip(x, y))).encode()
    imported = ctx.worker({"operation": "import", "files": ["合成 样品.csv"],
                           "params": {"kind": "absorbance"}}, [content])
    raw = imported["rows"][0]["raw"]
    assert raw["x"] == x and raw["y"] == y
    peaks = ctx.worker({"operation": "peaks", "params": {
        "raw": raw, "config": {"peaks": {"min_spacing": 20}}}})["sample"]
    positions = sorted(p["position"] for p in peaks["peaks"] if p["selected"])
    assert positions == [1512, 1738]
    ctx.observations["positions"] = positions
    for fmt in ["png", "csv", "xlsx"]:
        params = {"samples": [{"raw": raw, "analysis": peaks}], "format": fmt,
                  "table": "peaks", "view": "raw"}
        data = base64.b64decode(ctx.worker({"operation": "export", "params": params})["content"])
        if fmt == "xlsx":
            with zipfile.ZipFile(BytesIO(data)) as z:
                assert z.testzip() is None and b"1738" in z.read("xl/worksheets/sheet1.xml")
        elif fmt == "png":
            assert data.startswith(b"\x89PNG") and b"IEND" in data[-12:]
        else:
            assert b"1512" in data and b"1738" in data
    assert ctx.worker({"operation": "unknown", "params": {}})["code"] == "invalid_operation"
