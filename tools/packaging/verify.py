"""只从已核对的候选包启动。测试驱动可用开发工具，子进程看不到开发环境。"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import subprocess
import sys
import tempfile

from v1_0_0.inputs import HOSTS, digest
from v1_0_0.tree import check, check_archive, tree_id, safe


def read_candidate(directory):
    build = json.loads((directory / "build.json").read_bytes())
    check(build["schema"] == "ghostfamily-build/1" and build["candidate"], "未知候选包")
    archive = directory / str(safe(build["archive"]))
    check(len(safe(build["archive"]).parts) == 1 and not archive.is_symlink()
          and archive.stat().st_size == build["bytes"] and digest(archive) == build["sha256"],
          "压缩包摘要不一致")
    index = directory / "files.json"
    check(digest(index) == build["manifestSha256"], "清单内容已变化")
    files = json.loads(index.read_bytes())
    check(tree_id(files) == build["treeSha256"], "内容树摘要不一致")
    return build, archive, files


def environment(folder):
    env = dict(HOME=str(folder), TMPDIR=str(folder), TEMP=str(folder), TMP=str(folder),
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MPLCONFIGDIR=str(folder / "mpl"),
               MPLBACKEND="Agg", LANG="C.UTF-8")
    if os.name == "nt":
        system = os.environ["SystemRoot"]
        env.update(SystemRoot=system, USERPROFILE=str(folder), PATH=str(Path(system) / "System32"),
                   COMSPEC=str(Path(system) / "System32/cmd.exe"))
    else:
        env["PATH"] = "/usr/bin:/bin"
    return env


def sandbox(folder, package):
    # 本地 Linux 对照 v1 挂载布局。无网络、无用户目录、无系统 Python。
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--dev-bind", "/dev/null", "/dev/null", "--dev-bind", "/dev/urandom", "/dev/urandom",
            "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64"]
    paths = ["/usr/bin/sh", "/usr/lib64/ld-linux-x86-64.so.2"]
    paths.extend("/usr/lib/x86_64-linux-gnu/" + lib for lib in (
        "libc.so.6", "libm.so.6", "libpthread.so.0", "libdl.so.2", "librt.so.1",
        "libutil.so.1", "libgcc_s.so.1", "libstdc++.so.6", "libz.so.1",
    ))
    for path in paths:
        args.extend(["--ro-bind", path, path])
    args.extend(["--ro-bind", str(package), "/plugin", "--bind", str(folder), "/job",
                 "--symlink", "job", "/tmp", "--remount-ro", "/", "--chdir", "/job", "--"])
    return args


class Trial:
    def __init__(self, root, work, build, isolate):
        self.root, self.work, self.build = root, work, build
        self.isolate = isolate
        self.calls = 0
        self.observations = {}
        self.standalone = build["variant"] == "standalone"
        self.python = "python/python.exe" if os.name == "nt" else "python/bin/python3.11"
        self.suffix = ".cmd" if os.name == "nt" else ""

    def call(self, name, args, cwd, data=None, *, ok=True):
        self.calls += 1
        base = Path("/plugin") if self.isolate else self.root
        command = [str(base / name), *args]
        if self.isolate:
            command = sandbox(cwd, self.root) + command
        elif sys.platform == "darwin" and shutil.which("sandbox-exec"):
            command = ["sandbox-exec", "-p", "(version 1)(allow default)(deny network*)", *command]
        env = environment(Path("/job") if self.isolate else cwd)
        proc = subprocess.run(command, input=data, cwd=cwd, env=env,
                              capture_output=True, timeout=90)
        if (proc.returncode == 0) != ok:
            raise RuntimeError(f"{name} failed ({proc.returncode}) " +
                               (proc.stderr or proc.stdout)[-1200:].decode("utf8", "replace"))
        return proc.stdout or proc.stderr

    def cli(self, *args, params=None, ok=True):
        check(self.standalone, "SPS 包没有独立 CLI 契约")
        data = json.dumps(params).encode() if params is not None else None
        return self.call(self.build["plugin"] + self.suffix, args, self.work, data, ok=ok)

    def worker(self, request, inputs=()):
        with tempfile.TemporaryDirectory(dir=self.work) as job:
            folder = Path(job)
            for i, content in enumerate(inputs):
                (folder / f"input-{i}").write_bytes(content)
            (folder / "request.json").write_bytes(json.dumps(request).encode())
            if self.standalone:
                self.call("worker" + self.suffix, [], folder)
            elif self.isolate:
                self.call("run", [], folder)
            else:
                self.call(self.python, ["-I", "-B", "-X", "utf8", str(self.root / "runner.py")], folder)
            reply = json.loads((folder / "response.json").read_bytes())
            if "engine" in reply:
                check(reply["engine"] == self.build["engine"], "worker 引擎版本不一致")
            return reply

    def check_runtime(self):
        check(digest(self.root / self.python) == self.build["interpreterSha256"], "错误的解释器")
        module = self.build["plugin"]
        script = """import sys, importlib.metadata as md, json, pathlib, socket
assert sys.flags.isolated and sys.dont_write_bytecode
assert sys.prefix == sys.base_prefix
root = pathlib.Path(sys.executable).resolve().parents[0 if sys.platform=='win32' else 1]
assert pathlib.Path(sys.prefix).resolve() == root
def audit(name, args):
    if name in ('socket.connect','socket.sendto','socket.getaddrinfo'):
        raise RuntimeError('Network access during imports')
sys.addaudithook(audit)
mods = [__import__(n) for n in [sys.argv[1],'numpy','scipy','matplotlib']]
for m in mods:
    assert pathlib.Path(m.__file__).resolve().is_relative_to(root)
assert not any(d.name.lower() in ('pip','uv','pytest','setuptools','wheel','ruff') for d in md.distributions())
print(json.dumps([mods[0].__version__,{n:md.version(n) for n in sys.argv[2:]}]))
"""
        packages = {a["name"]: a["version"] for a in self.build["inputs"] if a["filename"].endswith(".whl")}
        actual = json.loads(self.call(self.python, ["-I", "-B", "-X", "utf8", "-c", script, module,
                                                     *sorted(packages)], self.work))
        check(actual == [self.build["engine"], packages], "运行版本与构建记录不符")
        if self.standalone:
            check(self.cli("--version").decode().strip() == self.build["engine"], "CLI 版本错误")
        if (self.root / "node.exe").is_file() or (self.root / "node").is_file():
            node = "node.exe" if os.name == "nt" else "node"
            version = self.call(node, ["--version"], self.work).decode().strip()
            check(version == "v" + next(a["version"] for a in self.build["inputs"] if a["name"] == "node"),
                  "Node 版本不一致")


def exercise(package, build, project, sandboxed, work):
    system, cpu, _ = HOSTS[build["target"]]
    check((sys.platform, platform.machine().lower()) == (system, cpu.lower()), "必须原生验收")
    check(build["plugin"] == project.name, "插件与验证器不匹配")
    check(not sandboxed or sys.platform == "linux", "仅 Linux 使用 bwrap")
    ctx = Trial(package, work, build, sandboxed)
    ctx.check_runtime()
    test = project / "sps-plugin/tests/candidate.py"
    runpy.run_path(str(test))["verify"](ctx)
    return {"plugin": build["plugin"], "target": build["target"], "variant": build["variant"],
            "revision": build["revision"], "sha256": build["sha256"], "treeSha256": build["treeSha256"],
            "native": "passed", "calls": ctx.calls, "synthetic": ctx.observations,
            "environment": "isolated", "spsHost": "not_tested",
            "network": "bwrap-unshare-all" if sandboxed else (
                "sandbox-exec deny network" if sys.platform == "darwin" and shutil.which("sandbox-exec")
                else "import-audit-only")}


def verify(directory, project, isolate, gui=False):
    build, archive, files = read_candidate(directory)
    with tempfile.TemporaryDirectory(prefix="GF ") as tmp:
        target = Path(tmp) / "离线 包"
        check_archive(archive, files, target)
        work = Path(tmp) / "合成 任务"
        work.mkdir()
        report = exercise(target, build, project, isolate, work)
        if gui:
            script = Path(__file__).resolve().parents[1] / "verification/gui.py"
            env = dict(os.environ, GHOSTFAMILY_TEST_ROOT=str(target))
            subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", script, project.name],
                           env=env, cwd=project, check=True, timeout=300)
            report["gui"] = "passed"
        check({p.relative_to(target).as_posix() for p in target.rglob("*")} ==
              {row["path"] for row in files}, "运行期间修改了离线包的目录树")
        for row in files:
            if row["type"] == "file":
                check(digest(target / row["path"]) == row["sha256"], "运行期间修改了离线包")
    (directory / "verification.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())
    print("archive verified", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("project", type=Path)
    p.add_argument("directory", type=Path)
    p.add_argument("--sandbox", action="store_true")
    p.add_argument("--gui", action="store_true")
    args = p.parse_args()
    verify(args.directory.resolve(), args.project.resolve(), args.sandbox, args.gui)
