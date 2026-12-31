"""跨平台 CLI 的隔离、竞争写入以及纯合成回归。"""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

import numpy as np
import pytest

from ghostftir import AnalysisError, tasks
from ghostftir.application import run_job
from ghostftir.export import fresh_file
from ghostftir.host import task_root


def test_publish_race_does_not_replace(tmp_path):
    target = tmp_path / "用户 的文件.csv"
    with pytest.raises((AnalysisError, FileExistsError)):
        with fresh_file(target) as candidate:
            candidate.write_bytes(b"ours")
            target.write_bytes(b"already here")
    assert target.read_bytes() == b"already here"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("fmt", ["png", "csv", "xlsx"])
def test_worker_returns_bytes_without_publishing_files(monkeypatch, tmp_path, fmt):
    # The SPS response is a byte payload. File publication belongs to the host.
    worker = runpy.run_path(str(Path(__file__).resolve().parents[1] / "sps-plugin/runner.py"))
    monkeypatch.chdir(tmp_path)
    calls = []

    def denied(*args):
        calls.append(True)
        raise PermissionError("No hard links")

    monkeypatch.setattr("ghostftir.export.publish_new", denied)
    raw = {"id": "A", "unit": "absorbance", "x": list(range(400, 800)),
           "y": [0.1] * 400}
    request = {"operation": "export", "params": {"format": fmt, "table": "raw",
                                                  "view": "raw", "samples": [{"raw": raw}]}}
    payload = base64.b64decode(worker["execute"](request)["content"], validate=True)
    assert not calls and not list(tmp_path.iterdir())
    if fmt == "csv":
        assert payload.startswith(b"\xef\xbb\xbf") and b"wavenumber_cm-1" in payload
    elif fmt == "xlsx":
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(payload), read_only=True)
        try:
            assert book.sheetnames == ["raw"] and len(list(book.active.values)) == 401
        finally:
            book.close()
    else:
        assert payload.startswith(b"\x89PNG") and b"IEND" in payload[-12:]


def test_reject_untrusted_task_root(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    path = task_root()
    path.mkdir()
    if os.name != "nt":
        path.chmod(0o755)
    with pytest.raises(AnalysisError, match="独占"):
        tasks.start()


def test_worker_xlsx_ignores_visible_but_unreadable_mime_table(tmp_path):
    # The macOS profile allows metadata queries even for files outside its read grant.
    runner = Path(__file__).resolve().parents[1] / "sps-plugin/runner.py"
    raw = {"id": "A", "unit": "absorbance", "x": list(range(400, 800)), "y": [0.1] * 400}
    request = {"operation": "export", "params": {"format": "xlsx", "table": "raw",
                                                  "samples": [{"raw": raw}]}}
    (tmp_path / "request.json").write_text(json.dumps(request), encoding="utf-8")
    (tmp_path / "mime.types").touch()
    script = """
import mimetypes, runpy, sys
from pathlib import Path
config = str(Path.cwd() / 'mime.types')
mimetypes.knownfiles[:] = [config]
restricted = []
def deny(event, args):
    if event == 'open' and args[0] == config:
        restricted.append(True)
        raise PermissionError(1, 'Unreadable system configuration')
sys.addaudithook(deny)
runpy.run_path(sys.argv[1], run_name='__main__')
assert not restricted
"""
    subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", script, runner],
                   cwd=tmp_path, check=True, timeout=30)
    assert json.loads((tmp_path / "response.json").read_bytes())["content"]


def test_another_process_cannot_recover_active_task(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    token = tasks.start()
    with tasks.open_task(token) as task:
        subprocess.run([sys.executable, "-I", "-B", "-c",
                        "from ghostftir.tasks import recover; recover()"],
                       check=True, timeout=15)
        assert (task.path / "active").is_file()
        task.close()
    assert not task.path.exists()


def test_frozen_generated_fit(tmp_path):
    example = Path(__file__).resolve().parents[1] / "examples/five_spectra.py"
    folder = tmp_path / "拟合 复验"
    job = runpy.run_path(str(example))["make_demo"](folder)
    for entry in folder.iterdir():
        entry.chmod(0o444)
    try:
        result = run_job(job, base=folder)
        assert not result["errors"]
        areas = [p["area"] for key in ("C", "D")
                 for p in result["samples"][key]["fit"]["peaks"]]
        # 仅由仓库五条合成谱生成。附加跨平台回归，不替代解析真值测试。
        np.testing.assert_allclose(areas, [4.515084576712897, 6.1730562976104535,
            7.282110622404961, 3.696718559586293, 7.384018308737211,
            8.439298329871738], rtol=1e-7, atol=1e-9)
    finally:
        for entry in folder.iterdir():
            entry.chmod(0o600)
