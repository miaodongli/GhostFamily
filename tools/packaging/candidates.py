"""以插件的配置选择原生目标。默认离线构建，只在显式 --fetch 时下载。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import subprocess
import sys

from v1_0_0.inputs import HOSTS
from v1_0_0.tree import check
from verify import read_candidate


HERE = Path(__file__).resolve().parent


def native_target():
    actual = sys.platform, platform.machine().lower()
    for target, info in HOSTS.items():
        if actual == (info[0], info[1].lower()):
            return target
    raise SystemExit(f"未验证的平台 {actual}")


def run(args):
    print("+", " ".join(map(str, args)), flush=True)
    subprocess.run(args, check=True)


def variants(choice):
    check(choice in {"standalone", "sps", "both"}, "未知候选类型")
    return ("standalone", "sps") if choice == "both" else (choice,)


def check_report(build, report, *, gui):
    identity = ("plugin", "target", "variant", "revision", "sha256", "treeSha256")
    check(all(report[k] == build[k] for k in identity)
          and report["native"] == "passed" and report["synthetic"], "缺少对应的原生验收")
    check(not gui or report.get("gui") == "passed", "缺少 GUI 验收")
    if build["variant"] == "sps" and build.get("launcher"):
        check(report.get("entry") == "run", "未验收包内 run")
        check(report.get("spsHost") == "not_tested"
              and report["protocolBaseline"] == build["protocolBaseline"], "协议验证范围错误")
        check(all(report["lifecycle"].get(name) == "passed" for name in
                  ("isolatedImports", "missingRuntime", "abnormalExit", "timeout")), "故障场景未完成")


def check_output(folder, plugin, target, variant, revision, *, verify, gui):
    required = ["build.json", "SHA256SUMS", "files.json"]
    if variant == "sps":
        required.append("catalog.json")
    if verify:
        required.append("verification.json")
    for name in required:
        check((folder / name).is_file(), f"{target} {variant} 缺少 {name}")
    build, _, _ = read_candidate(folder)
    identity = dict(plugin=plugin, target=target, variant=variant, revision=revision)
    check(all(build[k] == v for k, v in identity.items()), "候选包和请求不符")
    if verify:
        report = json.loads((folder / "verification.json").read_bytes())
        check_report(build, report, gui=gui)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("--target", default=native_target(), choices=HOSTS)
    parser.add_argument("--variant", choices=["standalone", "sps", "both"], default="standalone")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--gui", action="store_true")
    parser.add_argument("--pair-fixture", action="store_true", help="在归档外保留合成 GUI 导入请求供并发验证")
    parser.add_argument("--sandbox", action="store_true")
    parser.add_argument("--revision")
    args = parser.parse_args()
    if args.variant == "both":
        args.verify = True
    project = args.project.resolve(strict=True)
    target = args.target
    check(not args.verify or native_target() == target, "请在目标平台执行验证")
    check(args.verify or not (args.gui or args.sandbox), "验收选项需要 --verify")
    check(not args.pair_fixture or (args.gui and args.variant != "standalone"), "并发样例需要 SPS GUI 验收")
    repo = project.parent
    inputs = args.inputs or repo / ".gf-local" / "inputs"
    revision = args.revision or subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
    if not args.revision:
        subprocess.run(["git", "diff", "--quiet", "HEAD", "--", project.name,
                        "LICENSE", "THIRD_PARTY.md", "licenses", "tools/packaging", "tools/launcher"],
                       cwd=repo, check=True)
    dest = args.dest or repo / "artifacts" / revision[:12] / project.name / target
    for variant in variants(args.variant):
        target_dir = dest / variant
        opts = [project, "--variant", variant, "--target", target, "--inputs", inputs]
        command = [sys.executable, "-B", HERE / "pack.py"]
        if args.fetch:
            run([*command, "fetch", *opts])
        run([*command, "build", *opts, "--revision", revision, "--output", target_dir])
        if args.verify:
            verify = [sys.executable, "-B", HERE / "verify.py", project, target_dir]
            if args.gui:
                verify.append("--gui")
            if variant == "sps" and args.pair_fixture:
                verify.extend(["--pair-fixture", dest / "test-only" / "import.json"])
            if args.sandbox:
                verify.append("--sandbox")
            run(verify)
        check_output(target_dir, project.name, target, variant, revision,
                     verify=args.verify, gui=args.gui)
        print("candidate", target_dir, flush=True)


if __name__ == "__main__":
    main()
