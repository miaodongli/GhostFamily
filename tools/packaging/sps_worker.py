"""用包根 run 完成一次合成 SPS 作业。临时目录和进程均由调用方托管。"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from sps_contract import BASELINE, validate_entry, validate_manifest, validate_page
from v1_0_0.inputs import digest, sha
from v1_0_0.tree import canonical, check, safe

# 插件侧沙箱实验，按协议快照约束执行路径、可写目录与联网。非宿主实现。
MAC_PROFILE = r"""(version 1)
(deny default)
(allow process-exec (literal (param "ENTRY")))
(allow process-info* (target same-sandbox))
(allow sysctl-read)
(allow sysctl-write (sysctl-name "kern.grade_cputype"))
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo")
                   (global-name "com.apple.system.logger") (global-name "com.apple.system.notification_center"))
(allow system-mac-syscall (require-all (mac-policy-name "Sandbox") (mac-syscall-number 67)))
(allow file-read-metadata)
(allow file-read* (literal "/") (literal "/dev/urandom") (literal "/dev/random") (literal "/dev/zero")
                  (subpath "/Library/Apple/System") (subpath "/private/var/db/dyld")
                  (subpath "/private/var/db/timezone") (subpath "/private/var/db/uuidtext"))
(allow file-read* file-map-executable (subpath "/System/Library") (subpath "/usr/lib")
    (subpath "/Library/Apple/usr/lib") (subpath "/System/Cryptexes/OS/usr/lib")
    (subpath "/private/preboot/Cryptexes/OS/usr/lib") (subpath "/usr/share")
    (subpath "/bin") (subpath (param "PLUGIN")))
(allow file-read* file-write* (literal "/dev/null") (subpath (param "JOB")))
(deny network*)"""


@contextmanager
def readonly(root):
    paths = [root, *root.rglob("*")]
    modes = [(p, stat.S_IMODE(p.stat().st_mode)) for p in paths if os.name != "nt" or p.is_file()]
    try:
        for p, mode in reversed(modes):
            p.chmod(mode & ~0o222)
        yield
    finally:
        for p, mode in modes:
            p.chmod(mode)


def validate_package(root, build, project):
    check(build["protocolBaseline"] == BASELINE, "协议基线不匹配")
    launcher = build["launcher"]
    validate_entry(build["target"], (root / "run").read_bytes())
    check(digest(root / "run") == launcher["sha256"]
          and digest(root / "bootstrap.py") == launcher["bootstrapSha256"]
          and digest(root / safe(launcher["library"])) == build["interpreterSha256"]
          == launcher["librarySha256"], "启动器或动态库不符")
    m = validate_manifest((root / "sps.json").read_bytes())
    check((m["id"], m["version"]) == (build["plugin"], build["version"]), "清单身份不符")
    validate_page((root / "index.html").read_bytes(), (project / "sps-plugin/v1.js").read_bytes())
    if sys.platform == "darwin":
        for f in ["run", launcher["library"]]:
            subprocess.run(["codesign", "--verify", "--strict", str(root / f)], check=True, timeout=15)


def prepare_folders(job):
    job.mkdir()
    (job / "home").mkdir()
    (job / "tmp").mkdir()


def prepare(job, request, inputs):
    prepare_folders(job)
    for i, content in enumerate(inputs):
        (job / f"input-{i}").write_bytes(content)
    data = {"instance": "fixture", "document": "synthetic", "job": job.parent.name,
            "files": [], "params": {}, **request}
    (job / "request.json").write_bytes(json.dumps(data, allow_nan=False).encode())


def command(package, job, sandbox):
    if sandbox:
        return [*sandbox(job, package), "/plugin/run"]
    if os.name == "nt":
        return [str(package / "run.exe")]
    if sys.platform == "darwin":
        return ["/usr/bin/sandbox-exec", "-D", f"ENTRY={package / 'run'}", "-D",
                f"PLUGIN={package}", "-D", f"JOB={job}", "-p", MAC_PROFILE, str(package / "run")]
    return [str(package / "run")]


@contextmanager
def workspace(root, work, sandbox=None, *, slot=None):
    with tempfile.TemporaryDirectory(prefix="合成 ", dir=work) as tmp:
        base = Path(tmp).resolve()
        job = base / "job" if slot is None else work.resolve() / f"job-{int(slot)}"
        check(not job.exists() and not job.is_symlink(), "作业目录未清空")
        env = {"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin" if sandbox else "/bin"}
        package = root.resolve()
        if os.name == "nt":
            package = shutil.copytree(package, base / "plugin")
            (package / "run").rename(package / "run.exe")
            system = os.environ["SystemRoot"]
            env.update(SystemRoot=system, PATH=str(Path(system) / "System32"),
                       USERPROFILE=str(job / "home"), TEMP=str(job / "tmp"), TMP=str(job / "tmp"))
        home = Path("/job") if sandbox else job
        env.update(HOME=str(home / "home"), TMPDIR=str(home / "tmp"))
        if sys.platform == "darwin":
            env["LANG"] = "en_US.UTF-8"
        try:
            yield job, command(package, job, sandbox), env
        finally:
            if slot is not None and job.exists():
                # 仅删除本次测试在私有临时根下创建的作业，复制的 Windows 包仍由 tmp 托管。
                check(not job.is_symlink() and job.resolve().parent == work.resolve(), "作业路径异常")
                shutil.rmtree(job)


def response(job):
    reply = job / "response.json"
    check(not reply.is_symlink() and reply.is_file() and reply.stat().st_size <= 128 << 20,
          "工作进程响应文件缺失或超限")
    result = json.loads(reply.read_bytes())
    check(isinstance(result, dict), "response.json 顶层必须为对象")
    return result


@contextmanager
def process(job, cmd, env):
    child = subprocess.Popen(cmd, cwd=job, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=15)


def check_lifecycle(root, work, build, sandbox):
    # 使用一次性副本探测运行时和注入确定性故障。对成品的科学验收始终使用原始 runner。
    source = Path(__file__).resolve().parents[1] / "verification/embedded_probe.py"
    packages = {a["name"]: a["version"] for a in build["inputs"] if a["filename"].endswith(".whl")}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        probe = shutil.copytree(root, Path(tmp) / "probe")
        shutil.copyfile(source, probe / "runner.py")
        for action in ("runtime", "crash", "wait", "missing"):
            if action == "missing":
                (probe / safe(build["launcher"]["library"])).unlink()
            with workspace(probe, work, sandbox) as (job, cmd, env):
                prepare(job, {"operation": action, "params": {"plugin": build["plugin"],
                                                             "packages": sorted(packages)}}, [])
                poison = "/job" if sandbox else str(job)
                env.update(PYTHONPATH=poison, PYTHONHOME=poison, PYTHONUSERBASE=poison)
                (job / "foreign_job_module.py").write_text("raise AssertionError()", encoding="utf-8")
                if action == "runtime":
                    subprocess.run(cmd, cwd=job, env=env, check=True, timeout=60)
                    runtime = response(job)
                    link = runtime.pop("jobHardLink")
                    mime = runtime.pop("systemMime")
                    print("Private job link probe", link, flush=True)
                    print("System MIME metadata probe", mime, flush=True)
                    check(runtime == {"engine": build["engine"], "packages": packages,
                                      "python": build["python"].split("+")[0]}, "包内运行时与锁不符")
                    continue
                with process(job, cmd, env) as child:
                    if action == "wait":
                        end = time.monotonic() + 30
                        while not (job / "ready").exists():
                            check(child.poll() is None and time.monotonic() < end, "探针未就绪")
                            time.sleep(.01)
                        try:
                            child.wait(timeout=.1)
                        except subprocess.TimeoutExpired:
                            child.kill()
                        check(child.wait(timeout=10) not in (0, 38), "超时后进程未被回收")
                    else:
                        code = child.wait(timeout=30)
                        check(code == (37 if action == "crash" else 120), f"异常退出码不符 {action} {code}")
                    check(not (job / "response.json").exists(), "错误退出却有响应")
            check(not job.parent.exists(), "作业目录未清理")
    return {"isolatedImports": "passed", "missingRuntime": "passed",
            "abnormalExit": "passed", "timeout": "passed", "jobHardLink": link, "systemMime": mime}


class NativeTrial:
    standalone = False

    def __init__(self, root, work, build, sandbox):
        self.root, self.work, self.build = root, work, build
        self.sandbox = sandbox
        self.observations = {}
        self.calls = 0

    def worker(self, request, inputs=()):
        with workspace(self.root, self.work, self.sandbox) as (job, cmd, env):
            prepare(job, request, inputs)
            self.calls += 1
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, cwd=job, env=env,
                                  capture_output=True, timeout=90)
            if proc.returncode:
                raise RuntimeError(f"run exited {proc.returncode} " + proc.stderr[-1300:].decode("utf8", "replace"))
            reply = response(job)
            if "engine" in reply:
                check(reply["engine"] == self.build["engine"], "错误的引擎版本")
            return reply

    def gui(self, fixture, pair_fixture=None):
        with workspace(self.root, self.work, self.sandbox) as (job, cmd, env):
            prepare_folders(job)
            html = (self.root / "index.html").read_text(encoding="utf-8")
            payload = dict(job=str(job), cmd=cmd, env=env, fixture=fixture, html=html)
            script = Path(__file__).resolve().parents[1] / "verification/sps-gui.mjs"
            subprocess.run(["node", script], input=json.dumps(payload).encode(), cwd=self.work,
                           check=True, timeout=120)
            reply = response(job)
            check(reply["engine"] == self.build["engine"], "GUI 导入引擎不匹配")
            self.calls += 1
            self.observations["guiImportSha256"] = sha(canonical(reply))
            if pair_fixture:
                # 仅由本插件测试脚本构造，归档已经封存。只取合成输入，不保存结果数组。
                case = {"archive": self.build["sha256"], "expected": sha(canonical(reply)),
                        "text": fixture["text"], "request": json.loads((job / "request.json").read_bytes())}
                pair_fixture.parent.mkdir(parents=True, exist_ok=True)
                with pair_fixture.open("xb") as f:
                    f.write(canonical(case))
