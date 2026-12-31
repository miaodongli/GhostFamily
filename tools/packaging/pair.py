"""对两个已独立验收的完整 SPS 包重放合成 GUI 请求，不读取任何插件源码或开发环境。"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import platform
import sys
import tempfile
import time

from sps_worker import prepare, process, readonly, response, workspace
from v1_0_0.inputs import HOSTS, digest
from v1_0_0.tree import canonical, check, check_archive
from verify import read_candidate, sandbox


def load_case(bundle, folder, revision):
    build, archive, files = read_candidate(bundle / "sps")
    report = json.loads((bundle / "sps/verification.json").read_bytes())
    case = json.loads((bundle / "test-only/import.json").read_bytes())
    system, cpu, _ = HOSTS[build["target"]]
    check(build["variant"] == "sps" and build["launcher"]
          and (sys.platform, platform.machine().lower()) == (system, cpu.lower()), "需要本平台 SPS 包")
    check(report["native"] == report["gui"] == "passed"
          and build["sha256"] == report["sha256"] == case["archive"]
          and (not revision or build["revision"] == revision), "并发验证来源不符")
    check(case["request"]["operation"] == "import" and len(case["request"]["files"]) == 1
          and case["expected"] == report["synthetic"]["guiImportSha256"],
          "需要单文件合成导入样例")
    check_archive(archive, files, folder)
    return build, case, folder, files


def baseline(peers, work, isolation):
    # 来源标识可能依赖文件的绝对位置。使用与并发实验相同的路径逐个重建空作业，
    # 所有返回字段均参与对照，包括来源标识、坐标和读数。
    expected = []
    for i, (build, case, root, _) in enumerate(peers):
        with workspace(root, work, isolation, slot=i) as (job, cmd, env):
            prepare(job, case["request"], [case["text"].encode()])
            with process(job, cmd, env) as child:
                check(child.wait(timeout=90) == 0, "单独运行失败")
            reply = response(job)
            check(reply.get("engine") == build["engine"], "合成导入未成功")
            expected.append(digest(job / "response.json"))
    return expected


def run_once(peers, work, isolation, mode, victim, expected):
    with ExitStack() as stack:
        jobs = [stack.enter_context(workspace(root, work, isolation, slot=i))
                for i, (_, _, root, _) in enumerate(peers)]
        for i, (_, case, _, _) in enumerate(peers):
            job = jobs[i][0]
            data = [] if i == victim and mode == "failure" else [case["text"].encode()]
            prepare(job, case["request"], data)
            if i == victim and mode == "cancel":
                # bootstrap 在加载引擎前创建作业私有 home，借此确认取消的是已启动的入口。
                (job / "home").rmdir()
        processes = [stack.enter_context(process(*item)) for item in jobs]
        check(all(child.poll() is None for child in processes), "未形成并发")
        if mode == "cancel":
            job, child = jobs[victim][0], processes[victim]
            end = time.monotonic() + 30
            while not (job / "home").exists():
                check(child.poll() is None and time.monotonic() < end, "取消前未进入包内启动器")
                time.sleep(.002)
            child.kill()
            check(child.wait(timeout=10) != 0 and not (job / "response.json").exists(), "取消失败")
        for i, child in enumerate(processes):
            if i == victim and mode == "cancel":
                continue
            check(child.wait(timeout=90) == 0, "工作进程异常退出")
            result = response(jobs[i][0])
            if i == victim and mode == "failure":
                check("error" in result or "failure" in result, "未拒绝缺少输入的请求")
            else:
                check(digest(jobs[i][0] / "response.json") == expected[i],
                      f"并发回执与单独运行不符 {peers[i][0]['plugin']}")
    check(all(not job.exists() for job, _, _ in jobs), "私有工作目录未清理")


def verify(bundles, isolate, revision):
    with tempfile.TemporaryDirectory(prefix="GF 并发 ") as tmp, ExitStack() as stack:
        work = Path(tmp)
        peers = [load_case(d, work / str(i), revision) for i, d in enumerate(bundles)]
        check(peers[0][0]["plugin"] != peers[1][0]["plugin"], "需要两个独立插件")
        for _, _, root, _ in peers:
            stack.enter_context(readonly(root))
        isolation = sandbox if isolate else None
        expected = baseline(peers, work, isolation)
        scenarios = []
        for mode, victim in (("success", None), ("failure", 0), ("failure", 1),
                             ("cancel", 0), ("cancel", 1)):
            run_once(peers, work, isolation, mode, victim, expected)
            scenarios.append({"scenario": mode, "affected": peers[victim][0]["plugin"]
                              if victim is not None else None, "passed": True})
        for _, _, root, files in peers:
            for row in files:
                if row["type"] == "file":
                    check(digest(root / row["path"]) == row["sha256"], "并发运行改变了包内文件")
        return {"target": peers[0][0]["target"], "spsHost": "not_tested", "cases": scenarios,
                "archives": {build["plugin"]: build["sha256"] for build, *_ in peers},
                "matchedBaseline": {peer[0]["plugin"]: expected[i] for i, peer in enumerate(peers)}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("bundles", nargs=2, type=Path)
    parser.add_argument("--sandbox", action="store_true")
    parser.add_argument("--revision")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = verify(args.bundles, args.sandbox, args.revision)
    print(json.dumps(report))
    if args.output:
        with args.output.open("xb") as stream:
            stream.write(canonical(report) + b"\n")
