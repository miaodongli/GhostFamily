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
from sps_worker import NativeTrial, check_lifecycle, readonly, validate_package
from sps_contract import validate_inventory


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
    check(len(files) == build["entries"] and sum(row.get("size", 0) for row in files)
          == build["unpackedBytes"], "候选大小与清单不一致")
    if build.get("launcher"):
        check(build["variant"] == "sps", "未知原生启动器")
        validate_inventory(build, files)
    elif build["variant"] == "sps":
        check(build.get("toolVersion") == "1.0.0" and build["target"] == "linux-x64", "SPS 缺少原生启动器")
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


def sandbox(folder, package, mounts=None):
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
    args.extend(["--ro-bind", str(package), "/plugin"])
    for rel, source in (mounts or {}).items():
        args.extend(["--ro-bind", str(source), "/plugin/" + str(safe(rel))])
    args.extend(["--bind", str(folder), "/job",
                 "--symlink", "job", "/tmp", "--remount-ro", "/", "--chdir", "/job", "--"])
    return args


class Trial:
    def __init__(self, root, work, build, isolate, mounts=None):
        self.mounts = mounts
        self.root, self.work, self.build = root, work, build
        self.isolate = isolate
        self.calls = 0
        self.probed = 0
        self.observations = {}
        self.standalone = build["variant"] == "standalone"
        self.python = "python/python.exe" if os.name == "nt" else "python/bin/python3.11"
        self.suffix = ".cmd" if os.name == "nt" else ""

    def call(self, name, args, cwd, data=None, *, ok=True):
        self.calls += 1
        base = Path("/plugin") if self.isolate else self.root
        command = [str(base / name), *args]
        if self.isolate:
            command = sandbox(cwd, self.root, self.mounts) + command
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
        result = self._request(request, inputs, probe=False)
        # 未提供 OS 网络隔离的平台，再用同一包内解释器执行同一请求。
        # audit hook 检测 Python 层的联网、外部程序调用，不声称覆盖原生系统调用。
        if not self.isolate and not (sys.platform == "darwin" and shutil.which("sandbox-exec")):
            other = self._request(request, inputs, probe=True)
            check(set(result) == set(other), "审计重放的回执结构不同")
            self.probed += 1
        return result

    def _request(self, request, inputs, probe):
        with tempfile.TemporaryDirectory(dir=self.work) as job:
            folder = Path(job)
            for i, content in enumerate(inputs):
                (folder / f"input-{i}").write_bytes(content)
            (folder / "request.json").write_bytes(json.dumps(request).encode())
            if probe:
                script = r"""import os, runpy, sys
events = []
def audit(name, args):
    # CPython 3.11 的 platform.machine() 在 Windows 通过 ver 查询本机版本。
    if name == 'subprocess.Popen' and sys.platform == 'win32':
        cmd = os.path.join(os.environ['SystemRoot'], 'System32', 'cmd.exe')
        if args[:2] == (cmd, cmd + ' /c "ver"'):
            return
    # Matplotlib 可选的本机字体查询。仅允许已核对的程序和固定参数。
    if name == 'subprocess.Popen' and sys.platform in {'linux', 'darwin'}:
        if args[0] == 'fc-list' and args[1] in (['fc-list', '--help'], ['fc-list', '--format=%{file}\\n']):
            return
        if sys.platform == 'darwin' and args[:2] == ('system_profiler', ['system_profiler', '-xml', 'SPFontsDataType']):
            return
    if name in {'socket.connect','socket.sendto','socket.getaddrinfo','socket.gethostbyname',
                'socket.connect_ex','subprocess.Popen','os.system'}:
        events.append(name)
        raise RuntimeError('Unexpected external operation')
sys.addaudithook(audit)
runpy.run_path(sys.argv[1], run_name='__main__')
assert not events, events
"""
                self.call(self.python, ["-I", "-B", "-X", "utf8", "-c", script,
                                        str(self.root / "runner.py")], folder)
            elif self.standalone:
                self.call("worker" + self.suffix, [], folder)
            else:
                check(self.isolate, "旧版 SPS 脚本必须在 Linux 隔离挂载中验证")
                self.call("run", [], folder)
            reply = json.loads((folder / "response.json").read_bytes())
            if "engine" in reply:
                check(reply["engine"] == self.build["engine"], "worker 引擎版本不一致")
            return reply

    def check_runtime(self):
        executable = self.root / self.python
        for rel, source in (self.mounts or {}).items():
            if executable.is_relative_to(self.root / rel):
                executable = source / executable.relative_to(self.root / rel)
                break
        check(digest(executable) == self.build["interpreterSha256"], "错误的解释器")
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


def exercise(package, build, project, sandboxed, work, mounts=None, *, gui=False, pair_fixture=None):
    system, cpu, _ = HOSTS[build["target"]]
    check((sys.platform, platform.machine().lower()) == (system, cpu.lower()), "必须原生验收")
    check(build["plugin"] == project.name, "插件与验证器不匹配")
    check(not sandboxed or sys.platform == "linux", "仅 Linux 使用 bwrap")
    test = project / "sps-plugin/tests/candidate.py"
    if build["variant"] == "sps" and build.get("launcher"):
        validate_package(package, build, project)
        ctx = NativeTrial(package, work, build, sandbox if sandboxed else None)
        lifecycle = check_lifecycle(package, work, build, ctx.sandbox)
        suite = runpy.run_path(str(test))
        with readonly(package):
            suite["verify"](ctx)
            if gui:
                ctx.gui(suite["gui_case"](work), pair_fixture)
        return {"plugin": build["plugin"], "target": build["target"], "variant": "sps",
                "revision": build["revision"], "sha256": build["sha256"], "treeSha256": build["treeSha256"],
                "native": "passed", "calls": ctx.calls, "synthetic": ctx.observations,
                "entry": "run", "lifecycle": lifecycle, "gui": "passed" if gui else "not_tested",
                "spsHost": "not_tested", "protocolBaseline": build["protocolBaseline"],
                "network": "bwrap-unshare-all" if sandboxed else (
                    "sandbox-exec deny network" if sys.platform == "darwin" else "python-audit")}
    ctx = Trial(package, work, build, sandboxed, mounts)
    ctx.check_runtime()
    runpy.run_path(str(test))["verify"](ctx)
    return {"plugin": build["plugin"], "target": build["target"], "variant": build["variant"],
            "revision": build["revision"], "sha256": build["sha256"], "treeSha256": build["treeSha256"],
            "native": "passed", "calls": ctx.calls, "synthetic": ctx.observations,
            "environment": "isolated", "spsHost": "not_tested", "workersReplayed": ctx.probed,
            "network": "bwrap-unshare-all" if sandboxed else (
                "sandbox-exec deny network" if sys.platform == "darwin" and shutil.which("sandbox-exec")
                else "python-audit-imports-and-workers")}


def verify(directory, project, isolate, gui=False, pair_fixture=None):
    check(__debug__, "验收不能停用断言")
    build, archive, files = read_candidate(directory)
    with tempfile.TemporaryDirectory(prefix="GF ") as tmp:
        target = Path(tmp) / "离线 包"
        check_archive(archive, files, target)
        work = Path(tmp) / "合成 任务"
        work.mkdir()
        report = exercise(target, build, project, isolate, work, gui=gui, pair_fixture=pair_fixture)
        if gui and build["variant"] == "standalone":
            script = Path(__file__).resolve().parents[1] / "verification/gui.py"
            env = dict(os.environ, GHOSTFAMILY_TEST_ROOT=str(target))
            subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", script, project.name],
                           env=env, cwd=project, check=True, timeout=300)
            launcher = project / "sps-plugin/tests/bundled_gui.py"
            if launcher.is_file():
                subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", launcher, target],
                               cwd=work, check=True, timeout=100)
                report["nativeGuiLauncher"] = "passed"
            report["gui"] = "passed"
        check({p.relative_to(target).as_posix() for p in target.rglob("*")} ==
              {row["path"] for row in files}, "运行期间修改了离线包的目录树")
        for row in files:
            path = target / row["path"]
            check(not path.is_symlink(), "运行后发现链接")
            if os.name != "nt":
                check(path.stat().st_mode & 0o777 == row["mode"], "运行后权限发生变化")
            if row["type"] == "file":
                check(path.stat().st_nlink == 1, "运行后发现多链接文件")
                check(digest(target / row["path"]) == row["sha256"], "运行期间修改了离线包")
    (directory / "verification.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())
    print("archive verified", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("project", type=Path)
    p.add_argument("directory", type=Path)
    p.add_argument("--sandbox", action="store_true")
    p.add_argument("--gui", action="store_true")
    p.add_argument("--pair-fixture", type=Path)
    args = p.parse_args()
    verify(args.directory.resolve(), args.project.resolve(), args.sandbox, args.gui, args.pair_fixture)
