"""Regression through the existing standalone CLI and its documented Python API."""

import json
import os
import sys
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import ghostxps

root = Path(__file__).resolve().parents[1]
proof = root / "dist/verification"
samples = proof / "synthetic"
cli = ([os.environ["GHOSTXPS_CLI"]] if os.environ.get("GHOSTXPS_CLI")
       else [sys.executable, "-I", "-B", "-m", "ghostxps"])


def invoke(operation, *arguments, params=None, success=True):
    command = [*cli, operation, *map(str, arguments)]
    if params is not None:
        command += ["--params", "-"]
    run = subprocess.run(
        command,
        check=False,
        input=json.dumps(params),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=35,
    )
    assert (run.returncode == 0) == success, run.stderr or run.stdout[:600]
    print(operation, run.returncode)
    return json.loads(run.stdout)


assert (
    subprocess.check_output([*cli, "--version"], text=True).strip()
    == ghostxps.__version__
)
invoke("help", "fit")
one = samples / "C1s.vms"
assert invoke("inspect", one)["results"][0]["points"] == 481
cfg = json.loads((samples / "fit.json").read_bytes())
fit = invoke("fit", one, params=cfg)
assert fit == ghostxps.analyze("fit", one, **cfg)
(proof / "cli-fit.json").write_text(json.dumps(fit, ensure_ascii=False, indent=2), encoding="utf-8")
r = fit["results"][0]
positions = [x["center"] for x in r["peaks"]]
assert r["status"] == "converged" and all(
    abs(a - b) < 0.001 for a, b in zip(positions, [284.75, 286.85], strict=True)
)
print("exact CLI = API", positions, "RMSE", r["rmse"])
assert (
    invoke("fit", one, params={**cfg, "mode": "fixed"})["results"][0]["status"]
    == "fixed"
)
assert (
    invoke("fit", one, params={**cfg, "mode": "preview"})["results"][0]["status"]
    == "draft"
)
assert (
    invoke("fit", one, params={**cfg, "max_nfev": 1}, success=False)["errors"][0][
        "code"
    ]
    == "not_converged"
)
assert len(invoke("inspect", samples / "twice.vms")["results"]) == 2
assert invoke("inspect", samples / "kinetic.vms")["results"][0]["energy"] == "KE"
assert len(invoke("survey", samples / "survey.npl")["results"][0]["peaks"]) == 2
out = invoke(
    "quantify",
    samples / "survey.npl",
    params={"lines": [{"element": "C", "line": "1s", "region": [276, 293], "q": True}]},
)
assert out["results"][0]["status"] == "area_only"
assert invoke("reference", params={"element": "C", "line": "1s"})["rows"]
with TemporaryDirectory(dir=proof) as tmp:
    bad = Path(tmp) / "bad.csv"
    bad.write_text("a,b\n1,2")
    assert (
        invoke("inspect", bad, success=False)["errors"][0]["code"]
        == "unsupported_format"
    )
    output = Path(tmp) / "test.json"
    png = Path(tmp) / "test.png"
    invoke("fit", one, "--output", output, "--plot", png, params=cfg)
    assert json.loads(output.read_bytes())["peaks"] == r["peaks"]
    assert png.read_bytes().startswith(b"\x89PNG")
    kept = output.read_bytes()
    assert (
        invoke("fit", one, "--output", output, params=cfg, success=False)["errors"][0][
            "code"
        ]
        == "exists"
    )
    assert output.read_bytes() == kept
print("PASS: original CLI, Python, expected failures and no overwrite")
