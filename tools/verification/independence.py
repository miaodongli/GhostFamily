"""以 Git 树的临时副本改变测试依赖。永不在工作中的插件上加包。"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[2]


def fingerprint(path):
    h = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        key = p.relative_to(path).as_posix().encode()
        if p.is_symlink():
            value = ("link:" + os.readlink(p)).encode()
        elif p.is_file():
            with p.open("rb") as stream:
                value = hashlib.file_digest(stream, "sha256").digest()
        else:
            value = b"directory"
        h.update(key + b"\0" + value)
    return h.hexdigest()


def lock(folder):
    doc = tomllib.loads((folder / "uv.lock").read_text(encoding="utf-8"))
    return {row["name"]: row["version"] for row in doc["package"]}


def checkout(rev, name, dest):
    if not name.isidentifier() or not name.startswith("ghost"):
        raise ValueError("无效的插件标识")
    data = subprocess.check_output(["git", "archive", rev, name], cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(data)) as ar:
        if any(not (f.isfile() or f.isdir()) or f.name.split("/")[0] != name for f in ar):
            raise ValueError("临时副本不允许链接或仓库外路径")
        ar.extractall(dest, filter="data")
    project = dest / name
    run(project, "uv", "sync", "--locked", "--no-editable")
    return project


def run(folder, *args):
    subprocess.run(args, check=True, cwd=folder, timeout=420,
                   env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(folder / ".venv"),
                        "PYTHONDONTWRITEBYTECODE": "1", "OPENBLAS_NUM_THREADS": "1"})


def suite(folder):
    cmd = folder / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    run(folder, cmd, "-I", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests")


def test_isolation(args):
    repo = args.packages.resolve(strict=True)
    binary = repo / args.control / "linux-x64/standalone"
    record = json.loads((binary / "build.json").read_bytes())
    rev = record["revision"]
    if (args.control == args.change or record["plugin"] != args.control
            or len(rev) != 40 or any(c not in "0123456789abcdef" for c in rev)):
        raise ValueError("基准包身份错误")
    with tempfile.TemporaryDirectory() as tmp:
        control = checkout(rev, args.control, Path(tmp) / "control")
        experiment = checkout(rev, args.change, Path(tmp) / "experiment")

        def snapshot():
            return {
                "controlLock": hashlib.sha256((control / "uv.lock").read_bytes()).hexdigest(),
                "controlEnvironment": fingerprint(control / ".venv"),
                "controlArtifacts": fingerprint(repo / args.control),
                "controlSource": fingerprint(control / "src"),
            }

        suite(control)
        initial = snapshot()
        before = lock(experiment)
        run(experiment, "uv", "add", "--group", "test", "--no-sync", "iniconfig==2.3.0")
        run(experiment, "uv", "sync", "--locked", "--no-editable")
        after = lock(experiment)
        changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
        if changed != {"iniconfig"} or after["iniconfig"] != "2.3.0":
            raise ValueError(f"实验没有保持单变量 {changed}")
        suite(experiment)
        suite(control)
        final = snapshot()
        if final != initial or initial["controlLock"] != record["lockSha256"]:
            raise ValueError("对照插件的环境、依赖锁、源码或成品发生变化")
        print(json.dumps({"revision": rev, "experiment": args.change, "control": args.control,
                          "onlyChange": [before["iniconfig"], after["iniconfig"]],
                          "unchanged": final}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("packages", type=Path)
    parser.add_argument("--control", required=True)
    parser.add_argument("--change", required=True)
    test_isolation(parser.parse_args())
