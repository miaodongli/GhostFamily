"""Build a deterministic offline GhostXPS package. No package resolution or network."""

import base64
import csv
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
MANIFEST = json.loads((HERE / "sps.json").read_bytes())
LIB = Path("python/lib/python3.11")
SITE = LIB / "site-packages"
SOURCE = PROJECT / "src" / "ghostxps"
BIN = (PROJECT / ".venv/bin/python3.11").resolve(strict=True)
STD = BIN.parents[1] / "lib/python3.11"
ENV = PROJECT / ".venv/lib/python3.11/site-packages"
EXCLUDE = {
    "test",
    "tests",
    "__pycache__",
    "turtledemo",
    "examples",
    "sample_data",
    "benchmarks",
    "_pyinstaller",
    "include",
    "config-3.11-x86_64-linux-gnu",
    "lib2to3",
    "tkinter",
    "idlelib",
    "site-packages",
    "ensurepip",
    "venv",
    "distutils",
    "lib-dynload",
    "web_backend",
    "_precompute",
    "pkgconfig",
}


def content(root, rel):
    file = (root / rel).resolve(strict=True)
    if not file.is_relative_to(root) or not file.is_file():
        raise ValueError(f"Unexpected source: {rel}")
    return file.read_bytes()


def entries():
    if not BIN.is_relative_to(PROJECT / ".python"):
        raise ValueError("Expected the project-local CPython interpreter")
    check = subprocess.check_output(
        [
            BIN,
            "-I",
            "-B",
            "-S",
            "-c",
            "import platform,sys;print(sys.platform,platform.machine(),platform.python_version())",
        ],
        text=True,
    )
    if check.strip() != "linux x86_64 3.11.15":
        raise ValueError(check)
    yield Path("python/bin/python3.11"), BIN.read_bytes()
    yield LIB / "LICENSE.txt", content(STD, "LICENSE.txt")
    for f in STD.rglob("*.py"):
        rel = f.relative_to(STD)
        if EXCLUDE.intersection(rel.parts) or f.name in {
            "sitecustomize.py",
            "usercustomize.py",
            "antigravity.py",
        }:
            continue
        data = content(STD, rel)
        if f.name.startswith("_sysconfigdata_"):
            data = data.replace(os.fsencode(BIN.parents[1]), b"/plugin/python")
        yield LIB / rel, data
    project = tomllib.loads((PROJECT / "pyproject.toml").read_text())["project"]
    if project["name"] != "ghostxps" or project["version"] != "0.1.0":
        raise ValueError(
            "Revalidate the adapter against the new engine before building"
        )
    for name in [
        "__init__",
        "__main__",
        "api",
        "avantage",
        "cli",
        "fitting",
        "model",
        "output",
        "quantification",
        "readers",
        "reference",
        "vamas",
    ]:
        yield SITE / "ghostxps" / (name + ".py"), content(SOURCE, name + ".py")
    yield SITE / "ghostxps/data/edges.json", content(SOURCE, "data/edges.json")
    lock = (PROJECT / "requirements-ubuntu-py311.lock").read_text()
    yield Path("requirements-ubuntu-py311.lock"), lock.encode()
    for row in lock.splitlines():
        package, version = row.split("==")
        dist = package.replace("-", "_") + "-" + version + ".dist-info"
        rows = csv.reader(io.StringIO(content(ENV, dist + "/RECORD").decode()))
        licensed = False
        for filename, digest, _ in rows:
            if filename.startswith(("../../../bin/", "../../../share/man/")):
                continue
            path = Path(filename)
            if path.parts[0] == dist:
                if path.name.lower().startswith(("licen", "copying", "notice")):
                    licensed = True
                elif path.name != "METADATA" and "licenses" not in path.parts:
                    continue
            elif (
                EXCLUDE.intersection(path.parts)
                or path.suffix
                in {
                    ".pyi",
                    ".pyc",
                    ".pyo",
                    ".a",
                    ".h",
                    ".hpp",
                    ".c",
                    ".cpp",
                    ".pxd",
                    ".pyx",
                    ".pth",
                }
                or path.name.startswith(("test_", "conftest."))
                or (
                    path.suffix == ".so"
                    and (
                        "_tests." in path.name
                        or path.name.startswith(("_test_", "_ctest.", "_cytest."))
                    )
                )
            ):
                continue
            if ".." in path.parts or path.is_absolute() or path.as_posix() != filename:
                raise ValueError(filename)
            data = content(ENV, path)
            actual = (
                base64.urlsafe_b64encode(hashlib.sha256(data).digest())
                .rstrip(b"=")
                .decode()
            )
            if digest != "sha256=" + actual:
                raise ValueError(f"Wheel checksum mismatch: {filename}")
            yield SITE / path, data
        if not licensed:
            raise ValueError(f"Missing license: {package}")
    for name in ["sps.json", "run", "runner.py"]:
        yield Path(name), content(HERE, name)
    yield Path("index.html"), content(HERE, "dist/index.html")


def main():
    v = MANIFEST["version"]
    if MANIFEST["id"] != "ghostxps" or not re.fullmatch(r"\d+\.\d+\.\d+", v):
        raise ValueError("Invalid identity")
    target = HERE / "dist" / f"ghostxps-{v}.tar.gz"
    seen = set()
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        tmp = Path(work) / target.name
        with (
            tmp.open("wb") as out,
            gzip.GzipFile(
                filename="", fileobj=out, mode="wb", mtime=0, compresslevel=6
            ) as gz,
            tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as archive,
        ):

            def add(path, data=None):
                if (
                    path in seen
                    or ".." in path.parts
                    or path.is_absolute()
                    or "\\" in str(path)
                ):
                    raise ValueError(path)
                if path.parent.parts and path.parent not in seen:
                    add(path.parent)
                seen.add(path)
                desc = tarfile.TarInfo(path.as_posix())
                if data is None:
                    desc.type = tarfile.DIRTYPE
                    desc.mode = 0o755
                    archive.addfile(desc)
                    return
                if os.fsencode(PROJECT) in data:
                    raise ValueError(f"Local build path in {path}")
                desc.size = len(data)
                desc.mode = (
                    0o755 if str(path) in {"run", "python/bin/python3.11"} else 0o644
                )
                archive.addfile(desc, io.BytesIO(data))

            add(LIB / "lib-dynload")
            for path, data in sorted(entries()):
                add(path, data)
        tmp.replace(target)
    with target.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    meta = {k: MANIFEST[k] for k in ("id", "name", "author", "description", "version")}
    meta.update(size=target.stat().st_size, sha256=sha)
    (target.parent / "catalog.json").write_text(
        json.dumps([meta], ensure_ascii=False, indent=2) + "\n"
    )
    (target.parent / "SHA256SUMS").write_text(sha + "  " + target.name + "\n")
    print(f"{sha}  {target}\n{len(seen)} entries, {meta['size']} bytes")


if __name__ == "__main__":
    main()
