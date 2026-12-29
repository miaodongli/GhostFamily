"""按清单读取可再分发内容。解包时不执行 wheel、插件或安装脚本。"""
from __future__ import annotations

import ast
import base64
import csv
import hashlib
import io
import json
import stat
import tarfile
import zipfile
from pathlib import PurePosixPath as P

from .inputs import load, sha
from .tree import Tree, check, read, safe

PY_OMIT = {"site-packages", "ensurepip", "venv", "idlelib", "tkinter", "turtledemo",
           "lib2to3", "distutils", "test", "tests", "__pycache__", "__phello__"}
WHEEL_OMIT = {"test", "tests", "sample_data", "benchmarks", "examples", "_examples",
              "__pycache__", "include", "_pyinstaller", "_precompute", "npy-pkg-config", "pkgconfig"}
DEV_SUFFIXES = {".pyi", ".pyc", ".pyo", ".h", ".hpp", ".a", ".pxd", ".pyx", ".c",
                ".cpp", ".pth", ".whl", ".lib", ".pdb"}
WIN_LIBS = {"python.exe", "python3.dll", "python311.dll", "vcruntime140.dll", "vcruntime140_1.dll"}


def add_python(tree, path, windows, executable_digest):
    lib = P("python/Lib" if windows else "python/lib/python3.11")
    binary = "python/python.exe" if windows else "python/bin/python3.11"
    license_path = "python/LICENSE.txt" if windows else str(lib / "LICENSE.txt")
    if not windows:
        tree.directory(lib / "lib-dynload")
    with tarfile.open(path, "r:gz") as ar:
        for member in ar:
            if not member.isfile():
                continue
            key = member.name
            p = safe(key)
            if key in {binary, license_path}:
                pass
            elif windows and p.parent == P("python") and p.name in WIN_LIBS:
                pass
            elif windows and p.parent == P("python/DLLs") and p.suffix in {".pyd", ".dll"}:
                if p.name.startswith(("_test", "_tkinter", "tcl", "tk")) or "_test." in p.name:
                    continue
            elif p.is_relative_to(lib) and p.suffix == ".py":
                if PY_OMIT.intersection(p.parts) or p.name in {
                    "sitecustomize.py", "usercustomize.py", "__hello__.py", "antigravity.py", "turtle.py",
                }:
                    continue
            else:
                continue
            tree.add(key, ar.extractfile(member).read(), key == binary, locked_input=True)
    check(binary in tree.files and sha(tree.files[binary][1]) == executable_digest,
          "解释器与已批准的构建不符")
    check(license_path in tree.files and str(lib / "os.py") in tree.files, "标准库或许可缺失")
    return lib / "site-packages"


def license_file(rel):
    return ("licenses" in rel.parts or
            rel.name.lower().startswith(("licen", "copying", "notice", "authors", "copyright")))


def needed(rel, omit):
    # scipy 确实会导入 numpy.testing、f2py 和 _testutils，不能按字符串 'test' 模糊删除。
    if rel.parts[0].endswith(".data"):
        if not (rel.parts[1] == "scripts" or str(rel).split(".data/", 1)[1].startswith("data/share/man/")):
            raise ValueError(f"需要先审查此 wheel 的安装布局 {rel}")
        return False
    if license_file(rel) and not {"tests", "test"}.intersection(rel.parts):
        return True
    if rel.parts[0].endswith(".dist-info"):
        return rel.name == "METADATA"
    return not (
        WHEEL_OMIT.intersection(rel.parts) or rel.suffix in DEV_SUFFIXES
        or rel.name in {"py.typed", "conftest.py", "setup.cfg"}
        or rel.name.startswith("test_") or str(rel).startswith(omit)
        or (rel.suffix in {".so", ".pyd"} and ("_tests." in rel.name
            or rel.name.startswith(("_test_", "_ctest.", "_cytest."))))
    )


def add_wheel(tree, site, asset, archive, omit):
    info = asset.name.replace("-", "_") + "-" + asset.version + ".dist-info"
    record = info + "/RECORD"
    has_license = False
    with zipfile.ZipFile(archive) as z:
        entries = list(csv.reader(io.StringIO(z.read(record).decode("utf-8"))))
        hashes = {name: (h, size) for name, h, size in entries}
        check(len(hashes) == len(entries), f"重复的 RECORD 项 {asset.name}")
        full = [m for m in z.infolist() if not m.is_dir()]
        check(len(full) == len({m.filename for m in full}), "重复的 wheel 成员")
        for member in full:
            path = safe(member.filename)
            check(not stat.S_ISLNK(member.external_attr >> 16), f"wheel 链接 {path}")
            if not needed(path, omit):
                continue
            h, size = hashes[member.filename]
            data = z.read(member)
            value = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            check(h == "sha256=" + value and int(size) == len(data), f"RECORD 不一致 {path}")
            if license_file(path) and path.parts[0] == info:
                has_license = True
            tree.add(site / path, data, locked_input=True)
    check(has_license and str(site / info / "METADATA") in tree.files,
          f"运行依赖缺少许可或元数据 {asset.name}")


def add_node(tree, asset, file, windows):
    prefix = asset.filename.removesuffix(".tar.gz").removesuffix(".zip")
    if windows:
        with zipfile.ZipFile(file) as z:
            data = z.read(prefix + "/node.exe")
            license_data = z.read(prefix + "/LICENSE")
    else:
        with tarfile.open(file, "r:*") as src:
            data = src.extractfile(prefix + "/bin/node").read()
            license_data = src.extractfile(prefix + "/LICENSE").read()
    tree.add("node.exe" if windows else "node", data, True, locked_input=True)
    tree.add("licenses/Node.txt", license_data, locked_input=True)


def launcher(tree, name, windows, command):
    if windows:
        # 命令不借用 PATH 或开发机的运行时。工作目录保留给调用方的相对路径。
        args = command.replace("/", "\\").replace("$BASE", "%~dp0")
        script = '@echo off\r\nsetlocal\r\nset "OPENBLAS_NUM_THREADS=1"\r\nset "OMP_NUM_THREADS=1"\r\n'
        tree.add(name + ".cmd", (script + args + " %*\r\nexit /b %errorlevel%\r\n").encode(), True)
    else:
        command = command.replace('$BASE', '${BASE}')
        script = ('#!/bin/sh\nset -eu\ncase $0 in */*) dir=${0%/*};; *) dir=.;; esac\nBASE=$(CDPATH= cd -P -- "$dir" && pwd)/\n'
                  'export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1\nexec ' + command + ' "$@"\n')
        tree.add(name, script.encode(), True)


def application(tree, project, recipe, site, windows, standalone):
    plugin = project / "sps-plugin"
    name = recipe["id"]
    meta = load(project / "pyproject.toml")["project"]
    manifest = json.loads(read(plugin, "sps.json"))
    check(project.name == meta["name"] == manifest["id"] == name, "插件标识冲突")
    check(manifest["version"] == json.loads(read(plugin, "package.json"))["version"], "页面版本不一致")
    check(manifest["protocol"]["min"] == 1 and manifest["protocol"]["max"] >= 1
          and manifest["gui"] == "index.html" and manifest["worker"] == "run", "不兼容 v1")
    source = project / "src" / name
    versions = [ast.literal_eval(n.value) for n in ast.parse(read(source, "__init__.py")).body
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__"
                                                    for t in n.targets)]
    check(versions == [meta["version"]] == [recipe["engine"]], "请先复验新的计算引擎")
    modules = recipe["modules"] + recipe.get("adapters", {}).get("windows" if windows else "posix", [])
    for item in [m + ".py" for m in modules] + recipe["resources"]:
        tree.add(site / name / item, read(source, item))
    for item in ("sps.json", "runner.py"):
        tree.add(item, read(plugin, item))
    page = read(plugin, "dist/index.html")
    check(read(plugin, "v1.js") in page and len(page) <= 16 << 20, "缺少内联 SDK 或页面超限")
    tree.add("index.html", page)
    repo = project.parent
    tree.add("LICENSE", read(repo, "LICENSE"))
    tree.add("THIRD_PARTY.md", read(repo, "THIRD_PARTY.md"))
    for item in ["Specelys-Apache-2.0.txt", *recipe["frontend_licenses"]]:
        tree.add("licenses/" + item, read(repo, "licenses/" + item))
    for item in recipe.get("notices", []):
        tree.add("licenses/" + P(item).name, read(project, item))

    if standalone:
        exe = '"$BASEpython/python.exe"' if windows else '"$BASEpython/bin/python3.11"'
        launcher(tree, name, windows, f'{exe} -I -B -X utf8 -m {recipe["cli"]}')
        launcher(tree, "worker", windows, f'{exe} -I -B -X utf8 "$BASErunner.py"')
        if gui := recipe.get("gui"):
            for item in gui["files"]:
                tree.add(item, read(plugin, item))
            tree.add("local.html", read(plugin, "dist/local.html"))
            node = '"$BASEnode.exe"' if windows else '"$BASEnode"'
            launcher(tree, name + "-gui", windows, f'{node} "$BASE{gui["entry"]}" --bundled')
    else:
        tree.add("run", read(plugin, "run"), True)
    return manifest


def compose(project, recipe, target, variant, inputs, binary_digest):
    standalone = variant == "standalone"
    check(standalone or (variant == "sps" and target == "linux-x64"), "SPS v1 当前仅支持 Linux x64")
    windows = target == "windows-x64"
    tree = Tree(project.parent, project, project.as_posix())
    for asset, archive in inputs.items():
        if asset.name == "cpython":
            site = add_python(tree, archive, windows, binary_digest)
        elif asset.name == "node":
            add_node(tree, asset, archive, windows)
        else:
            add_wheel(tree, site, asset, archive, tuple(recipe["trim"]["omit"]))
    manifest = application(tree, project, recipe, site, windows, standalone)
    return tree, manifest, site
