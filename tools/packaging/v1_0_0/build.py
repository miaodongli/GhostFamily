"""生产清单、组件候选、离线发行物与可审计的构建记录。"""
from __future__ import annotations

import fnmatch
import json
from pathlib import Path
import re
import subprocess
import tempfile

from . import VERSION
from .inputs import HOSTS, digest, load, obtain, select, sha
from .payload import compose
from .tree import canonical, check, check_archive, read, tree_id


def component_id(target, python, abi, source_hash, files):
    return sha(canonical([target, python, abi, source_hash, tree_id(files)]))


def components(recipe, site, manifest, target, assets):
    # 聚合相互独立的根，不从其他插件推断必需依赖。
    interpreter = "python/python.exe" if target == "windows-x64" else "python/bin"
    proposals = {"interpreter": ("cpython", [interpreter])}
    inputs = {asset.name: asset.sha256 for asset in assets}
    for label, spec in recipe["components"].items():
        check(label not in proposals and spec["source"] in inputs, "组件来源未声明或命名冲突")
        proposals[label] = spec["source"], [str(site / root) for root in spec["roots"]]
    actual = {r["path"] for r in manifest}
    used = set()
    result = {}
    for label, (source, roots) in proposals.items():
        matches = sorted(p for p in actual if any(
            fnmatch.fnmatchcase(p, root) and p.count("/") == root.count("/") for root in roots))
        if not matches:
            continue
        subset = [r for r in manifest if any(r["path"] == d or r["path"].startswith(d + "/")
                                              for d in matches)]
        names = {r["path"] for r in subset}
        check(not names & used, "组件路径重叠")
        used.update(names)
        result[label] = {
            "roots": matches,
            "source": source, "sourceSha256": inputs[source],
            "digest": component_id(target, recipe["python"], "cp311", inputs[source], subset),
            "bytes": sum(i.get("size", 0) for i in subset),
            "entries": len(subset),
        }
    return result


def revision_of(project):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()


def emit(args, project, recipe, assets, executable, revision, temp):
    target, variant = args.target, args.variant
    tree, manifest, site = compose(project, recipe, target, variant, assets, executable)
    version, name = manifest["version"], manifest["id"]
    check(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version) and
          re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name), "插件名称或版本无效")
    check(re.fullmatch(r"[a-z][a-z0-9_.]*", recipe["cli"]), "CLI 入口必须是模块名")
    files = tree.manifest()
    extension = ".zip" if target == "windows-x64" else ".tar.gz"
    basename = f"{name}-{version}" + ("" if variant == "sps" else f"-{target}")
    archive = temp / (basename + extension)
    tree.write(archive)
    check_archive(archive, files)
    manifest_file = temp / "files.json"
    manifest_file.write_bytes(canonical(files) + b"\n")
    recipe_hash = sha(read(project, "release/build.toml"))
    tools = Path(__file__).resolve().parent
    record = {
        "schema": "ghostfamily-build/1", "candidate": True, "variant": variant,
        "plugin": name, "version": version, "engine": recipe["engine"], "revision": revision,
        "target": target, "abi": "cp311", "system": HOSTS[target][2],
        "python": recipe["python"], "interpreterSha256": executable,
        "inputs": [entry.record() for entry in assets],
        "lockSha256": digest(project / "uv.lock"),
        "toolVersion": VERSION, "toolLockSha256": digest(tools.parent / "uv.lock"),
        "toolSha256": sha(canonical({p.name: digest(p) for p in [*tools.glob("*.py"),
                                                              tools / "runtimes.toml", tools.parent / "pack.py"]})),
        "trim": recipe["trim"]["version"], "recipeSha256": recipe_hash,
        "sdkSha256": digest(project / "sps-plugin/v1.js"),
        "treeSha256": tree_id(files), "manifestSha256": digest(manifest_file),
        "archive": archive.name, "sha256": digest(archive), "bytes": archive.stat().st_size,
        "unpackedBytes": tree.size, "entries": len(files),
        "components": components(recipe, site, files, target, assets),
        "checks": {"inputHashes": "passed", "wheelRecords": "passed",
                   "archiveVsManifest": "passed", "native": "see verification.json",
                   "spsHost": "not_tested"},
    }
    frontend = project / "sps-plugin/package-lock.json"
    if frontend.exists():
        record["frontendLockSha256"] = digest(frontend)
    if variant == "sps":
        catalog = {k: manifest[k] for k in ("id", "version", "name", "description", "author") if k in manifest}
        catalog.update(size=record["bytes"], sha256=record["sha256"])
        (temp / "catalog.json").write_bytes(canonical([catalog]) + b"\n")
    (temp / "build.json").write_bytes((json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode())
    (temp / "SHA256SUMS").write_bytes("".join(
        f"{digest(p)}  {p.name}\n" for p in sorted(temp.iterdir())).encode())
    print(archive.name, record["sha256"], record["bytes"], "bytes", len(files), "entries")


def execute(args, project, recipe):
    check(recipe["schema"] == 1 and recipe["packager"] == VERSION, "打包器版本不符")
    check(args.target in HOSTS and args.target in recipe["targets"], "未声明的目标系统")
    check(args.variant != "sps" or args.target == "linux-x64", "只能生成 Linux SPS v1 包")
    check(recipe["python"].split("+")[0] == read(project, ".python-version").decode().strip(),
          "发行解释器必须与插件自己的版本声明一致")
    selected, executable = select(project, recipe, args.target,
                                  args.variant == "standalone" and "gui" in recipe)
    assets = obtain(selected, args.inputs.resolve(), args.command == "fetch")
    if args.command == "fetch":
        print("verified", len(assets), "inputs")
        return
    revision = args.revision or revision_of(project)
    check(re.fullmatch("[0-9a-f]{40}", revision), "需要有效的 Git 提交")
    output = args.output.absolute()
    check(not output.exists() and not output.is_symlink(), "拒绝覆盖已有候选目录")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        package = Path(staging) / "candidate"
        package.mkdir()
        emit(args, project, recipe, assets, executable, revision, package)
        check(not output.exists() and not output.is_symlink(), "目标目录已出现")
        package.rename(output)
