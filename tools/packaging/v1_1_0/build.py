"""完整独立包与原生 SPS 包。构建记录和本地目录均在归档外。"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import tempfile

from sps_contract import BASELINE, validate_inventory, validate_manifest, validate_page
from v1_0_0.build import components, component_id, revision_of
from v1_0_0.inputs import HOSTS, digest, load, obtain, select, sha
from v1_0_0.payload import add_wheel, compose
from v1_0_0.tree import Tree, canonical, check, check_archive, read, tree_id

from . import VERSION
from .launcher import embed

TOOLS = Path(__file__).resolve().parents[1]


def native(project, recipe, target, assets, executable):
    plugin = project / "sps-plugin"
    repo = project.parent
    metadata = load(project / "pyproject.toml")["project"]
    raw = read(plugin, "sps.json")
    manifest = validate_manifest(raw)
    name = manifest["id"]
    check(name == project.name == metadata["name"] == recipe["id"], "插件身份冲突")
    check(manifest["version"] == json.loads(read(plugin, "package.json"))["version"], "GUI 版本冲突")
    source = project / "src" / name
    versions = [ast.literal_eval(n.value) for n in ast.parse(read(source, "__init__.py")).body
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__"
                                                   for t in n.targets)]
    check(versions == [metadata["version"]] == [recipe["engine"]], "未批准的计算引擎")
    page = read(plugin, "dist/index.html")
    validate_page(page, read(plugin, "v1.js"))

    tree = Tree(repo, project, project.as_posix())
    runtime, = [file for asset, file in assets.items() if asset.name == "cpython"]
    site, launcher = embed(tree, runtime, target, executable, recipe["launcher"])
    for asset, file in assets.items():
        if asset.name != "cpython":
            add_wheel(tree, site, asset, file, tuple(recipe["trim"]["omit"]))
    platform = "windows" if target == "windows-x64" else "posix"
    modules = recipe["modules"] + recipe.get("adapters", {}).get(platform, [])
    excluded = set(recipe["sps_omit_modules"])
    check(excluded <= set(modules), "裁剪声明包含未知模块")
    for item in [m + ".py" for m in modules if m not in excluded] + recipe["resources"]:
        tree.add(site / name / item, read(source, item))
    tree.add("sps.json", raw)
    tree.add("index.html", page)
    tree.add("runner.py", read(plugin, "runner.py"))
    for item in ("LICENSE", "THIRD_PARTY.md"):
        tree.add(item, read(repo, item))
    for license_name in ["Specelys-Apache-2.0.txt", *recipe["frontend_licenses"]]:
        tree.add("licenses/" + license_name, read(repo, "licenses/" + license_name))
    for item in recipe.get("notices", []):
        tree.add("licenses/" + Path(item).name, read(project, item))
    return tree, manifest, site, launcher


def tool_hash():
    sources = [TOOLS / "pack.py", TOOLS / "sps_contract.py", TOOLS / "v1_0_0/runtimes.toml"]
    for folder in ("v1_0_0", "v1_1_0"):
        sources.extend((TOOLS / folder).glob("*.py"))
    return sha(canonical({p.relative_to(TOOLS).as_posix(): digest(p) for p in sources}))


def emit(args, project, recipe, assets, executable, revision, out):
    target, variant = args.target, args.variant
    launcher = None
    if variant == "sps":
        tree, m, site, launcher = native(project, recipe, target, assets, executable)
        suffix = f"-sps-{m['version']}-{target}.tar.gz"
    else:
        tree, m, site = compose(project, recipe, target, variant, assets, executable)
        validate_manifest(tree.files["sps.json"][1])
        suffix = f"-{m['version']}-{target}" + (".zip" if target == "windows-x64" else ".tar.gz")
    archive = out / (m["id"] + suffix)
    files = tree.manifest()
    tree.write(archive)
    check_archive(archive, files)
    index = out / "files.json"
    index.write_bytes(canonical(files) + b"\n")
    groups = components(recipe, site, files, target, assets)
    if launcher:
        library = launcher["library"]
        source = next(a.sha256 for a in assets if a.name == "cpython")
        group = [row for row in files if row["path"] == library]
        groups["interpreter"] = {
            "roots": [library], "source": "cpython", "sourceSha256": source,
            "digest": component_id(target, recipe["python"], "cp311", source, group),
            "entries": 1, "bytes": group[0]["size"],
        }
    record = {
        "schema": "ghostfamily-build/1", "candidate": True, "variant": variant,
        "plugin": m["id"], "version": m["version"], "engine": recipe["engine"],
        "revision": revision, "target": target, "abi": "cp311", "system": HOSTS[target][2],
        "python": recipe["python"], "inputs": [asset.record() for asset in assets],
        "interpreterSha256": launcher["librarySha256"] if launcher else executable,
        "launcher": launcher, "protocolBaseline": BASELINE if launcher else None,
        "lockSha256": digest(project / "uv.lock"), "toolVersion": VERSION,
        "toolLockSha256": digest(TOOLS / "uv.lock"), "toolSha256": tool_hash(),
        "trim": recipe["trim"]["version"], "recipeSha256": sha(read(project, "release/build.toml")),
        "sdkSha256": digest(project / "sps-plugin/v1.js"),
        "treeSha256": tree_id(files), "manifestSha256": digest(index),
        "archive": archive.name, "sha256": digest(archive), "bytes": archive.stat().st_size,
        "unpackedBytes": tree.size, "entries": len(files), "components": groups,
        "checks": {"inputHashes": "passed", "wheelRecords": "passed",
                   "archiveVsManifest": "passed", "native": "see verification.json",
                   "spsHost": "not_tested"},
    }
    frontend = project / "sps-plugin/package-lock.json"
    if frontend.is_file():
        record["frontendLockSha256"] = digest(frontend)
    if launcher:
        validate_inventory(record, files)
        row = {k: m[k] for k in ("id", "version", "name", "description", "author") if k in m}
        row.update(size=record["bytes"], sha256=record["sha256"])
        (out / "catalog.json").write_bytes(canonical([row]) + b"\n")
        record["catalogFilename"] = f"{m['id']}-{m['version']}.tar.gz"
    (out / "build.json").write_bytes((json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode())
    (out / "SHA256SUMS").write_bytes("".join(
        f"{digest(p)}  {p.name}\n" for p in sorted(out.iterdir())).encode())
    print(archive.name, record["sha256"], record["bytes"], "bytes", len(files), "entries")


def execute(args, project, recipe):
    check(recipe["schema"] == 1 and recipe["packager"] == VERSION, "打包器版本不符")
    check(args.target in HOSTS and args.target in recipe["targets"], "未声明的目标系统")
    check(re.fullmatch(r"[a-z][a-z0-9_.]*", recipe["cli"]), "CLI 入口必须是模块名")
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
