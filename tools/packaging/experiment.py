"""仅本机 Linux 实验。临时拆出相同目录，在两个隔离视图中运行包内入口。"""
import argparse
import errno
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import time

from v1_0_0.build import component_id
from v1_0_0.tree import canonical, check, check_archive
from verify import environment, exercise, read_candidate, sandbox

PROBE = """
from pathlib import Path
import hashlib, json, os, stat
data = json.loads(Path('manifest.json').read_bytes())
root = Path('/plugin')
assert len(list(root.rglob('*'))) == len(data)
for e in data:
    p = root / e['path']
    assert not p.is_symlink()
    assert stat.S_IMODE(p.stat().st_mode) == e['mode'], e['path']
    assert os.statvfs(p).f_flag & os.ST_RDONLY, e['path']
    if e['type'] == 'dir':
        assert p.is_dir()
    else:
        assert hashlib.sha256(p.read_bytes()).hexdigest() == e['sha256'], e['path']
assert not Path('/usr/bin/python3').exists()
assert not Path('/store').exists()
"""


def common_roots(left, right):
    matching = {}
    for obj in left["components"].values():
        if any(obj == other for other in right["components"].values()):
            for path in obj["roots"]:
                matching[path] = obj["digest"]
    return matching


def split(package, tmp, shared):
    build, archive, files = package
    home = tmp / build["plugin"]
    source = home / "full"
    check_archive(archive, files, source)
    view = home / "private"
    view.mkdir()
    mounts = {}
    for root, key in shared.items():
        original = source / root
        target = tmp / "store" / key / root
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            if original.is_dir():
                shutil.copytree(original, target)
            else:
                shutil.copy2(original, target)
        mounts[root] = target
    for entry in files:
        name = entry["path"]
        if any(name.startswith(root + "/") for root in mounts):
            continue
        if entry["type"] == "dir":
            (view / name).mkdir()
        elif name in mounts:
            (view / name).touch()
        else:
            shutil.copy2(source / name, view / name)
    job = home / "job"
    job.mkdir()
    (job / "manifest.json").write_bytes(canonical(files))
    command = sandbox(job, view, mounts)
    subprocess.run([*command, "/plugin/python/bin/python3.11", "-I", "-B", "-c", PROBE],
                   check=True, env=environment(Path("/job")), timeout=60)
    project = Path(__file__).resolve().parents[2] / build["plugin"]
    original = json.loads((archive.parent / "verification.json").read_bytes())
    check(original["sha256"] == build["sha256"] and original["native"] == "passed",
          "缺少同一完整包的原生对照")
    work = home / "synthetic"
    work.mkdir()
    actual = exercise(view, build, project, True, work, mounts)
    check(original["synthetic"] == actual["synthetic"], "拆分后合成结果改变")
    return (job, [*command, "/plugin/run"]), actual["synthetic"]


def paired(peers, bad, cancel):
    children, pipes = {}, {}
    try:
        for i, (job, cmd, payload, _) in enumerate(peers):
            (job / "response.json").unlink(missing_ok=True)
            (job / "request.json").unlink(missing_ok=True)
            os.mkfifo(job / "request.json", 0o600)
            children[i] = subprocess.Popen(cmd, env=environment(Path("/job")))
        # 两个真实 worker 都已打开同名的、各自私有的请求管道，确保发生并发。
        limit = time.monotonic() + 50
        for i, (job, *_) in enumerate(peers):
            while True:
                check(children[i].poll() is None and time.monotonic() < limit, "worker 未到达并发点")
                try:
                    pipes[i] = os.open(job / "request.json", os.O_WRONLY | os.O_NONBLOCK)
                    break
                except OSError as ex:
                    if ex.errno != errno.ENXIO:
                        raise
                    time.sleep(.03)
        if cancel is not None:
            children[cancel].kill()
            check(children[cancel].wait(timeout=10) != 0, "取消没有终止任务")
        for i, (job, _, payload, data) in enumerate(peers):
            if i == cancel:
                continue
            (job / "input-0").write_bytes(data)
            msg = canonical({} if i == bad else payload)
            check(os.write(pipes[i], msg) == len(msg), "写入请求失败")
            os.close(pipes.pop(i))
        for i, (job, *_) in enumerate(peers):
            if i == cancel:
                check(not (job / "response.json").exists(), "取消的任务写回了结果")
                continue
            check(children[i].wait(timeout=60) == 0, "worker 崩溃")
            answer = json.loads((job / "response.json").read_bytes())
            if i == bad:
                check("error" in answer or "failure" in answer, "错误请求未拒绝")
            elif i == 0:
                check(answer["rows"][0]["raw"]["x"] == [100, 101, 102], "FTIR 输入串入其他任务")
            else:
                rows = json.loads(answer["payload"])["rows"]
                check(len(rows) == 1 and len(rows[0]["raw"]["x"]) == 481, "XPS 输入串入其他任务")
        if cancel is not None:
            # 关闭写端前确认底层 reader 已退出，并非仅终止了启动器。
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    os.write(pipes[cancel], b" ")
                except BrokenPipeError:
                    break
                time.sleep(.02)
            else:
                raise RuntimeError("取消后仍有 worker 持有管道")
    finally:
        for fd in pipes.values():
            os.close(fd)
        for proc in children.values():
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


def run(packages):
    a, b = [read_candidate(packages / p / "linux-x64/sps") for p in ("ghostftir", "ghostxps")]
    check(a[0]["revision"] == b[0]["revision"], "需要同一轮验收产物")
    shared = common_roots(a[0], b[0])
    check(shared, "缺少可复用的候选组件")
    for build, _, files in (a, b):
        for obj in build["components"].values():
            subset = [r for r in files if any(r["path"] == d or r["path"].startswith(d + "/")
                                              for d in obj["roots"])]
            inputs = {i["name"]: i["sha256"] for i in build["inputs"]}
            check(inputs[obj["source"]] == obj["sourceSha256"], "组件来源不一致")
            check(component_id(build["target"], build["python"], build["abi"],
                               obj["sourceSha256"], subset) == obj["digest"], "组件摘要不一致")
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        f, f_numbers = split(a, tmp, shared)
        x, x_numbers = split(b, tmp, shared)
        fixture = tmp / "generated.vms"
        src = Path(__file__).resolve().parents[2]
        runpy.run_path(str(src / "ghostxps/sps-plugin/tests/synthetic.py"))["vamas"](fixture)
        peers = [
            (*f, {"operation": "import", "files": ["模拟.csv"], "params": {"kind": "absorbance"}},
             b"Wavenumber,Absorbance\n100,1\n101,2\n102,1\n"),
            (*x, {"operation": "import", "files": ["generated.vms"], "params": {"payload": '{"cmd":"import"}'}},
             fixture.read_bytes()),
        ]
        for failed, stopped in [(None, None), (0, None), (1, None), (None, 0), (None, 1)]:
            paired(peers, failed, stopped)
        saved = sum(p.stat().st_size for p in (tmp / "store").rglob("*") if p.is_file())
        check(saved > 0, "没有匹配的运行时文件")
    all_files = {r["path"]: r for r in a[2] if r["type"] == "file"}
    equal = [r for r in b[2] if r == all_files.get(r["path"])]
    check(not tmp.exists(), "临时目录遗留")
    return {"revision": a[0]["revision"], "matchingFiles": len(equal),
            "matchingBytes": sum(r["size"] for r in equal), "sharedBytes": saved,
            "components": len(set(shared.values())), "mountRoots": len(shared),
            "verifiedTrees": 2, "concurrentCases": 5, "tempRemoved": True,
            "matchedWholePackage": {"ghostftir": f_numbers, "ghostxps": x_numbers}}


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("packages", type=Path)
    print(json.dumps(run(cli.parse_args().packages), indent=2))
