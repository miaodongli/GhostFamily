"""只从已经核验的 CPython 构建取头文件与运行库，目标机原生编译。"""
import importlib.metadata
from pathlib import Path, PurePosixPath
import platform
import subprocess
import sys
import tarfile
import tempfile

from sps_contract import validate_entry
from v1_0_0.inputs import HOSTS, sha
from v1_0_0.payload import add_python
from v1_0_0.tree import Tree, check, read, safe

LIBRARIES = {
    "windows-x64": "python/python311.dll",
    "macos-arm64": "python/lib/libpython3.11.dylib",
    "linux-x64": "python/lib/libpython3.11.so.1.0",
}


def compile_entry(directory, target, source):
    (directory / "main.c").write_bytes(source)
    if target == "macos-arm64":
        compiler = ["xcrun", "clang"]
        version = subprocess.check_output([*compiler, "--version"], text=True).splitlines()[0]
        flags = ["-arch", "arm64", "-mmacosx-version-min=14.0", "-Wl,-no_uuid"]
    else:
        compiler = [sys.executable, "-I", "-B", "-m", "ziglang", "cc"]
        version = "zig cc " + importlib.metadata.version("ziglang")
        flags = (["-target", "x86_64-linux-gnu.2.28", "-ldl", "-s"] if target == "linux-x64"
                 else ["-target", "x86_64-windows-gnu", "-s"])
    dest = "run.exe" if target == "windows-x64" else "run"
    command = ["-std=c11", "-O2", "-Wall", "-Iinclude", "main.c", *flags, "-o", dest]
    subprocess.run([*compiler, *command], cwd=directory, check=True, timeout=180)
    if target == "macos-arm64":
        subprocess.run(["codesign", "--verify", "--strict", dest], cwd=directory, check=True)
    binary = read(directory, dest)
    validate_entry(target, binary)
    return binary, version, command


def embed(tree, archive, target, binary_sha, version):
    system, cpu, _ = HOSTS[target]
    check((sys.platform, platform.machine().lower()) == (system, cpu.lower()), "SPS 需要原生构建")
    check(version == "1.0.0", "未验证的启动器版本")
    sources = Path(__file__).resolve().parents[2] / "launcher" / ("v" + version.replace(".", "_"))
    code, bootstrap = read(sources, "main.c"), read(sources, "bootstrap.py")
    windows = target == "windows-x64"
    header = PurePosixPath("python/include" if windows else "python/include/python3.11")
    lib = LIBRARIES[target]
    # 保留原版对解释器、标准库、许可的校验。SPS 仅交付嵌入库，不带第二个入口。
    runtime = Tree()
    site = add_python(runtime, archive, windows, binary_sha)
    tree.directory("python/DLLs" if windows else site.parent / "lib-dynload")
    for name, (_, data) in runtime.files.items():
        if name not in {"python/python.exe", "python/bin/python3.11", lib}:
            tree.add(name, data, locked_input=True)
    with tempfile.TemporaryDirectory(prefix="gf-cc-") as tmp:
        directory = Path(tmp)
        with tarfile.open(archive, "r:gz") as tar:
            for entry in tar:
                if not entry.isfile():
                    continue
                path = safe(entry.name)
                if path.is_relative_to(header) and path.suffix == ".h":
                    dst = directory / "include" / path.relative_to(header)
                    dst.parent.mkdir(exist_ok=True, parents=True)
                    with dst.open("xb") as out:
                        out.write(tar.extractfile(entry).read())
                elif entry.name == lib:
                    tree.add(lib, tar.extractfile(entry).read(), locked_input=True)
        check(lib in tree.files, "缺少对应的 CPython 动态库")
        binary, compiler, flags = compile_entry(directory, target, code)
    tree.add("run", binary, True)
    tree.add("bootstrap.py", bootstrap)
    return site, {"version": version, "sourceSha256": sha(code), "bootstrapSha256": sha(bootstrap),
                  "sha256": sha(binary), "library": lib, "librarySha256": sha(tree.files[lib][1]),
                  "compiler": compiler, "flags": flags}
