"""比对经 GitHub 摘要核验的报告和本地重建物。无网络访问，不执行归档内容。"""
import argparse
import json
from pathlib import Path
import zipfile

from candidates import check_report
from verify import read_candidate
from v1_0_0.tree import check

METADATA = ("build.json", "files.json", "SHA256SUMS")


def compare(packages, reports, *, record=False):
    # 只从本地已知目录选择路径，不允许外部报告指定文件系统路径。
    local = {}
    revisions = set()
    for file in sorted(packages.glob("*/*/*/build.json")):
        folder = file.parent
        build, _, _ = read_candidate(folder)
        key = folder.relative_to(packages).parts
        check(key == (build["plugin"], build["target"], build["variant"]), "候选路径不匹配")
        local[key] = (folder, build)
        revisions.add(build["revision"])
    check(local and len(revisions) == 1, "需要同一次提交的本地候选")
    results = {}
    for report in sorted(reports.glob("verification-*.zip")):
        with zipfile.ZipFile(report) as archive:
            names = archive.namelist()
            # 旧报告只有元数据。新报告还包含两份压缩包，不在此处解包或执行。
            meta = [f for f in archive.infolist() if not f.filename.endswith((".tar.gz", ".zip"))]
            check(len(names) == len(set(names)) and sum(f.file_size for f in meta)
                  <= 32 << 20, "重复或超出限额的验收报告")
            for name in names:
                if name not in {"sps/build.json", "standalone/build.json"}:
                    continue
                prefix = name.split("/")[0] + "/"
                remote = json.loads(archive.read(name))
                key = remote["plugin"], remote["target"], remote["variant"]
                check(key in local and key not in results and prefix == key[-1] + "/", "未知或重复的包")
                folder, build = local[key]
                for item in METADATA:
                    check(archive.read(prefix + item) == (folder / item).read_bytes(),
                          f"{key} 重建结果不一致 {item}")
                data = archive.read(prefix + "verification.json")
                verify = json.loads(data)
                check_report(build, verify, gui=key[-1] == "standalone" or bool(build.get("launcher")))
                if build.get("launcher"):
                    check(archive.read(prefix + "catalog.json") == (folder / "catalog.json").read_bytes(),
                          "目录元数据不匹配")
                results[key] = data
    check(local.keys() == results.keys(), f"缺少验收报告 {local.keys() - results.keys()}")
    for key, (folder, build) in local.items():
        print(*key, build["sha256"], "OK")
        if record:
            output = folder / "verification.actions.json"
            if output.exists():
                check(output.read_bytes() == results[key], "已有其他原生报告")
            else:
                with output.open("xb") as stream:
                    stream.write(results[key])
            primary = folder / "verification.json"
            if not primary.exists():
                with primary.open("xb") as stream:
                    stream.write(results[key])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("packages", type=Path)
    parser.add_argument("reports", type=Path)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    compare(args.packages, args.reports, record=args.record)
