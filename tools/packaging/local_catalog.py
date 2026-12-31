"""将显式选中的同平台 SPS 候选复制到一个全新本机目录。没有网络或安装操作。"""
import argparse
import json
from pathlib import Path
import shutil
import tarfile
import tempfile

from sps_contract import validate_manifest
from v1_0_0.inputs import digest
from v1_0_0.tree import canonical, check, check_archive
from verify import read_candidate


def convert(candidates, output):
    check(candidates and not output.exists() and not output.is_symlink(), "请指定全新目录")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp) / "catalog"
        folder.mkdir()
        target, entries = None, {}
        for source in candidates:
            build, archive, files = read_candidate(source)
            check(build["variant"] == "sps" and target in (None, build["target"]), "目录仅接受同平台 SPS 包")
            target = build["target"]
            check_archive(archive, files)
            with tarfile.open(archive, "r:gz") as tar:
                manifest = validate_manifest(tar.extractfile("sps.json").read(1 + (512 << 10)))
            name = manifest["id"]
            check(name not in entries, "同一目录不允许重复插件")
            dest = folder / f"{name}-{manifest['version']}.tar.gz"
            entry = {k: manifest[k] for k in ("id", "version", "name", "description", "author") if k in manifest}
            entry.update(size=build["bytes"], sha256=build["sha256"])
            check(build["catalogFilename"] == dest.name and [entry] == json.loads(
                (source / "catalog.json").read_bytes()), "候选目录元数据不一致")
            shutil.copyfile(archive, dest)
            check(digest(dest) == entry["sha256"], "复制后摘要不一致")
            entries[name] = entry
        (folder / "catalog.json").write_bytes(canonical(list(entries.values())) + b"\n")
        check(not output.exists() and not output.is_symlink(), "目标已存在")
        folder.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("candidates", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    convert(args.candidates, args.output)
