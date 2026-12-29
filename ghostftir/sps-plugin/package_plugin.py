#!/usr/bin/env python3
"""Build the SPS Linux x86-64 GhostFTIR archive offline (Python >= 3.11).

    python3 -I -B package_plugin.py --project ..

The project, its existing venv and the uv CPython distribution are read-only
inputs. No installer, network, project code or third-party module is invoked.
The runner expects /plugin mounted read-only and /job writable in a sandbox.
"""
import argparse
import base64
import csv
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import tomllib

VERSION = "0.2.0"
PYTHON = "3.11.15"
LIB = Path("python/lib/python3.11")
SITE = LIB / "site-packages"
ROOT = Path(__file__).resolve().parent
PLUGIN_VERSION = json.loads((ROOT / "sps.json").read_text())["version"]
if (not re.fullmatch(r"\d+\.\d+\.\d+", PLUGIN_VERSION)
        or json.loads((ROOT / "package.json").read_text())["version"] != PLUGIN_VERSION):
    raise ValueError("Plugin version mismatch")
TARGET = ROOT / f"dist/ghostftir-{PLUGIN_VERSION}.tar.gz"
RUN = b"""#!/bin/sh
set -eu
cd /job
export MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
exec /plugin/python/bin/python3.11 -I -B /plugin/runner.py
"""
# Only production wheels and their transitive dependencies. The lock also
# contains pytest, pip, setuptools, build tools and fixture writers.
RUNTIME = """contourpy cycler et_xmlfile fonttools kiwisolver matplotlib numpy
openpyxl packaging pillow pybaselines pyparsing python-dateutil scipy tzdata xlrd""".split()
MODULES = """__init__ application baselines cli host _posix comparison core detection export
fitting peaks preview processing tasks templates readers/__init__ readers/common
readers/jcamp readers/native readers/tables""".split()
SKIP_PYTHON = {
    "site-packages", "ensurepip", "venv", "idlelib", "tkinter", "turtledemo",
    "lib2to3", "distutils", "config-3.11-x86_64-linux-gnu", "lib-dynload",
    "__phello__", "__hello__.py", "antigravity.py", "turtle.py", "sitecustomize.py",
    "usercustomize.py",
}
SKIP_DIRS = {
    "test", "tests", "sample_data", "benchmarks", "examples", "_examples", "__pycache__",
    "include", "_pyinstaller", "_precompute", "npy-pkg-config", "pkgconfig",
}
SKIP_PREFIXES = (
    "matplotlib/mpl-data/plot_directive/", "matplotlib/mpl-data/images/",
    "matplotlib/backends/web_backend/", "matplotlib/testing/",
)
SKIP_EXTS = {".pyi", ".pyc", ".pyo", ".h", ".hpp", ".a", ".pxd", ".pyx", ".c", ".cpp", ".pth"}


def skip_wheel_file(rel):
    # SciPy imports numpy.f2py, numpy.testing and _testutils at runtime.
    # Exclude fixtures and test binaries, not those public import targets.
    return (SKIP_DIRS.intersection(rel.parts) or rel.suffix in SKIP_EXTS
            or rel.name in {"py.typed", "conftest.py", "setup.cfg"}
            or rel.name.startswith("test_") or rel.as_posix().startswith(SKIP_PREFIXES)
            or (rel.suffix == ".so" and ("_tests." in rel.name or
                rel.name.startswith(("_test_", "_ctest.", "_cytest.")))))


def local_file(root, rel):
    """Never follow data symlinks outside the selected distribution."""
    path = (root / rel).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"Unexpected runtime file {rel}")
    return path


def runtime(project):
    venv = project / ".venv"
    exe = (venv / "bin/python3.11").resolve(strict=True)
    version = subprocess.check_output(
        [exe, "-I", "-B", "-S", "-c",
         "import sys,platform; print(sys.platform, platform.machine(), platform.python_version())"],
        env={"LANG": "C.UTF-8"}, text=True,
    ).strip()
    if version != f"linux x86_64 {PYTHON}":
        raise ValueError(f"Expected Linux x86-64 CPython {PYTHON}, found {version}")
    yield Path("run"), RUN, None
    yield Path("sps.json"), local_file(ROOT, "sps.json"), None
    yield Path("runner.py"), local_file(ROOT, "runner.py"), None
    yield Path("index.html"), local_file(ROOT, "dist/index.html"), None
    # This uv build links the interpreter and core extensions into the ELF.
    yield Path("python/bin/python3.11"), exe, None
    stdlib = exe.parents[1] / "lib/python3.11"
    yield LIB / "LICENSE.txt", local_file(stdlib, "LICENSE.txt"), None
    for base, dirs, files in os.walk(stdlib):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS | SKIP_PYTHON]
        for name in files:
            if name.endswith(".py") and not name.startswith(".") and name not in SKIP_PYTHON:
                rel = (Path(base) / name).relative_to(stdlib)
                source = local_file(stdlib, rel)
                # uv writes its absolute installation path into sysconfig data.
                # Keep Python's introspection usable without embedding a home path.
                if name.startswith("_sysconfigdata_"):
                    source = source.read_bytes().replace(os.fsencode(exe.parents[1]), b"/plugin/python")
                    if b"/home/" in source or b"/Users/" in source:
                        raise ValueError("Unrelocated CPython build prefix")
                yield LIB / rel, source, None

    # GhostFTIR is an editable install. Copy its application modules directly,
    # excluding the absolute editable-install .pth, venv scripts and user files.
    app = tomllib.loads((project / "pyproject.toml").read_text("utf-8"))["project"]
    if (app["name"], app["version"]) != ("ghostftir", VERSION):
        raise ValueError(f"Expected GhostFTIR {VERSION}")
    for module in MODULES:
        rel = Path("ghostftir") / f"{module}.py"
        yield SITE / rel, local_file(project / "src", rel), None

    site = (venv / "lib/python3.11/site-packages").resolve(strict=True)
    lock = dict(line.split("==") for line in
                (project / "requirements-ubuntu-py311.lock").read_text("utf-8").splitlines()
                if line and not line.startswith("#"))
    for wheel in RUNTIME:
        info = f"{wheel.replace('-', '_')}-{lock[wheel]}.dist-info"
        found_license = False
        with local_file(site, info + "/RECORD").open(encoding="utf-8", newline="") as record:
            for raw, digest, _ in csv.reader(record):
                rel = Path(raw)
                if raw.startswith(("../../../bin/", "../../../share/man/")):
                    continue
                if rel.is_absolute() or ".." in rel.parts or rel.as_posix() != raw:
                    raise ValueError(f"Unsafe wheel entry {raw}")
                # Preserve bundled sub-licenses even in paths containing "include".
                if rel.parts[0] == info:
                    if rel.name.lower().startswith(("licen", "copying", "notice")):
                        found_license = True
                    elif (rel.name != "METADATA" and "licenses" not in rel.parts
                          and not rel.name.startswith("AUTHORS")):
                        continue
                elif skip_wheel_file(rel):
                    continue
                if not digest.startswith("sha256="):
                    raise ValueError(f"Missing digest for {rel}")
                yield SITE / rel, local_file(site, rel), digest
        if not found_license:
            raise ValueError(f"Missing license for {wheel}")


def build(project, output):
    # CPython requires the extension directory to detect its relocated prefix.
    entries = {LIB / "lib-dynload": (None, None)}
    for path, src, digest in runtime(project):
        if (not path.parts or path.is_absolute() or ".." in path.parts or "\\" in str(path)
                or not str(path).isprintable() or path in entries):
            raise ValueError(f"Invalid or duplicate entry {path}")
        entries[path] = (src, digest)
        for parent in path.parents:
            if parent.parts:
                entries.setdefault(parent, (None, None))

    # Stable paths, order, modes, owner IDs, timestamps and gzip header.
    size = count = 0
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=output.parent, delete=False)
    partial = Path(tmp.name)
    try:
        with (
            tmp,
            gzip.GzipFile(filename="", fileobj=tmp, mode="wb", compresslevel=6, mtime=0) as gz,
            tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as archive,
        ):
            for path, (src, digest) in sorted(entries.items()):
                info = tarfile.TarInfo(path.as_posix())
                if src is None:
                    info.type, info.mode = tarfile.DIRTYPE, 0o755
                    archive.addfile(info)
                    continue
                data = src if isinstance(src, bytes) else src.read_bytes()
                if os.fsencode(project) in data:
                    raise ValueError(f"Embedded project path: {path}")
                if digest:
                    actual = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
                    if digest != "sha256=" + actual:
                        raise ValueError(f"Wheel file changed: {path}")
                info.mode = 0o755 if str(path) in {"run", "python/bin/python3.11"} else 0o644
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
                size += info.size
                count += 1
        partial.chmod(0o644)
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)
    with output.open("rb") as f:
        print(f"{hashlib.file_digest(f, 'sha256').hexdigest()}  {output}")
    print(f"{count} files, {size} bytes unpacked, {output.stat().st_size} bytes compressed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=ROOT.parent)
    parser.add_argument("--output", type=Path, default=TARGET)
    args = parser.parse_args()
    build(args.project.resolve(strict=True), args.output)
