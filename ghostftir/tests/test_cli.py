"""Run a command from a different directory, never using the source tree as cwd."""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from ghostftir.host import task_root

CLI = Path(sys.executable).with_name("ghostftir.exe" if os.name == "nt" else "ghostftir")
assert CLI.is_file(), "install the local package first"


@pytest.fixture
def cli(tmp_path):
    env = dict(os.environ, XDG_RUNTIME_DIR=str(tmp_path), OPENBLAS_NUM_THREADS="1")
    for name in ("DISPLAY", "PYTHONPATH", "WAYLAND_DISPLAY"):
        env.pop(name, None)

    def command(*args, status=0, data=None):
        r = subprocess.run([CLI,*args], env=env, cwd=tmp_path, capture_output=True,
                           input=json.dumps(data) if data is not None else None,
                           text=True, encoding="utf-8", timeout=30)
        assert r.returncode == status, (r.stdout, r.stderr)
        assert "private-sentinel" not in r.stdout + r.stderr
        assert "0.6876289" not in r.stdout + r.stderr
        return json.loads(r.stdout or r.stderr)
    command.env = env
    return command


def test_direct_descending_percent_plot(cli, tmp_path, monkeypatch):
    from ghostftir.preview import make_figure
    from ghostftir.tasks import open_task
    from PIL import Image
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    source = tmp_path / "descending.csv"
    source.write_text("Wavenumber,%T\n1702,90\n1701,78\n1700,91\n")
    stamp = source.stat().st_mtime_ns
    task = cli("start")["task"]
    try:
        image = Path(cli("plot", source.name, "--task", task)["local_preview"])
        with Image.open(image) as img:
            img.verify()
        with open_task(task) as active:
            out = active.read()
        row = out["samples"]["S1"]
        assert not row["stages"] and not row["peaks"]
        ax = make_figure(out, view="raw").axes[0]
        assert ax.xaxis_inverted() and ax.get_ylabel() == "Transmittance (%)"
        assert ax.get_xlabel() == "Wavenumber (cm⁻¹)"
        assert list(ax.lines[0].get_xdata()) == [1700, 1701, 1702]
        assert list(ax.lines[0].get_ydata()) == [91, 78, 90]
        assert source.stat().st_mtime_ns == stamp
    finally:
        cli("end", task)
    assert not image.exists()


def test_redaction_and_explicit_export(cli,tmp_path):
    private = tmp_path/"private-sentinel.csv"
    private.write_text("Wavenumber,Absorbance\n102,0.5\n101,0.6876289\n100,0.5\n")
    original = private.read_bytes()
    assert cli("run","-",data={"inputs":[str(private)]})["status"] == "ok"
    assert list(tmp_path.iterdir()) == [private]
    assert cli("plot",str(private),"-o","before.png","--label","测试")["saved"]
    assert cli("plot",str(private),"-o","before.png",status=2)["code"] == "output_exists"
    assert cli("run","-","--table","raw","-o",str(private),data={"inputs":[str(private)]},
               status=2)["code"] == "output_exists"
    assert private.read_bytes() == original
    assert cli("run","-",data={"inputs":[{"path":str(private),"read":{"restricted":True}}]},
               status=2)["code"] == "scope_unsupported"
    assert cli("run","-",data={"inputs":[str(private),"missing.csv"]},status=3)["status"] == "partial"


def test_old_versions_and_independent_tasks(cli,tmp_path):
    for name,value in zip("AB", [.4,.6]):
        (tmp_path/f"{name}.csv").write_text(
            "Wavenumber,Absorbance\n" + "".join(f"{x},{value}\n" for x in range(100,110)))
    job = {"inputs":["A.csv","B.csv"],"steps":[],
           "compare":{"reference":"S1","difference":{}}}
    a,b = (cli("start")["task"] for _ in range(2))
    for k in [1,1.25]:
        job["compare"]["difference"]["k"] = k
        cli("run","-","--task",a,data=job)
    cli("cancel",b)
    assert cli("status",a)["version"] == 2
    for v,expect in [("1",.2), ("2",.1)]:
        cli("export",a,"--version",v,"--table","difference","-o",v+".csv")
        with (tmp_path/(v+".csv")).open(encoding="utf-8-sig") as f:
            assert all(float(r["intensity"]) == pytest.approx(expect) for r in csv.DictReader(f))
    cli("end",a)
    assert cli("status",a,status=2)["code"] == "missing_task"


def test_interrupt_active_job(cli,tmp_path,monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    t = cli("start")["task"]
    path = task_root() / t
    proc = subprocess.Popen([CLI,"run","-","--task",t],env=cli.env,cwd=tmp_path,
                            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            if (path/"active").exists():
                break
            time.sleep(.05)
        assert (path/"active").exists()
        result = cli("cancel",t)
        assert result["status"] == "cancelled"
        assert proc.wait(timeout=3) == 130
        assert not path.exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.communicate(timeout=5)


def test_audit_local_open_and_network_attempts(cli, tmp_path):
    # The hook runs in a separate process and sees only this synthetic workspace.
    for filename in ("allowed.csv", "blocked.csv", "neighbor.csv"):
        (tmp_path / filename).write_text("Wavenumber,Absorbance\n111,1\n112,2\n113,1\n")
    probe = r"""
from pathlib import Path
import os, sys
from ghostftir.application import run_job
from ghostftir import AnalysisError
work = Path.cwd()
access, network = [], []
def audit(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        network.append(event)
    if event == "open" and isinstance(args[0], (str, bytes)):
        raw = os.fsdecode(args[0])
        # Windows 依赖库打开空设备时只给出裸设备名 nul，不能把它展开为工作目录内的文件。
        if os.name == "nt" and raw.casefold() == os.devnull.casefold() and args[1] is None:
            return
        path = Path(raw).absolute()
        if path.parent == work:
            access.append((path.name, args[1]))
sys.addaudithook(audit)
try:
    run_job({"inputs":[{"path":"blocked.csv", "read":{"restricted":True}}]})
except AnalysisError as err:
    assert err.code == "scope_unsupported"
else:
    raise AssertionError("partial permission accepted")
assert not access
out = run_job({"inputs":["allowed.csv"], "steps":[], "peaks":{}})
assert len(out["samples"]["S1"]["peaks"]) == 1
assert access == [("allowed.csv", "r")], access
assert not network
"""
    proc = subprocess.run([sys.executable, "-c", probe], env=cli.env, cwd=tmp_path,
                          capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
