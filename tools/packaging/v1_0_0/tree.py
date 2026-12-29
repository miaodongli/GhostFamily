"""可复现的内容树。只允许内存中的普通文件或目录，归档不跟随链接。"""
from __future__ import annotations

import gzip
import io
import json
from pathlib import PurePosixPath, PureWindowsPath
import re
import stat
import tarfile
import zipfile

from .inputs import sha

MAX_FILES = 100_000
MAX_EXPANDED = 1 << 30
MAX_ARCHIVE = 512 << 20
DENY = {".git", ".python", ".env", ".venv", "node_modules", "__pycache__",
        "tests", "test", "examples", ".validation", "verification", ".sps-installed.json"}
FORBIDDEN = {".vgp", ".vgd", ".vms", ".npl", ".jdx", ".spa", ".spc", ".xlsx",
             ".xls", ".csv", ".pyc", ".pyo", ".whl", ".pth", ".pfx", ".key", ".pem", ".env"}
HOME_PATH = re.compile(
    rb"(?i)(?<![a-z0-9_.-])(?:/(?:home|Users)/[\w.-]+/|/mnt/[a-z]/|[a-z]:\\+users\\+[\w.-]+\\+)"
)
PRIVATE = re.compile(rb"(?:\bgh[pousr]_[\w]{20,}|github_pat_[\w]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY)")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def safe(path):
    key = str(path)
    rel = PurePosixPath(key)
    check(rel.parts and not rel.is_absolute() and key == rel.as_posix()
          and key.isprintable() and not any(c in key for c in '\\:*?"<>|')
          and all(p not in {".", ".."} and not p.endswith((" ", "."))
                  and not PureWindowsPath(p).is_reserved() for p in rel.parts),
          f"不安全的归档路径 {key}")
    return rel


def read(root, rel):
    """只取指定根下、未经软链接或目录联接转向的显式文件。"""
    base = root.resolve(strict=True)
    current = base
    for part in safe(rel).parts:
        current = current / part
        info = current.lstat()
        check(not stat.S_ISLNK(info.st_mode)
              and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
              f"不接受链接 {rel}")
    check(current.is_file() and current.resolve(strict=True).is_relative_to(base), str(rel))
    return current.read_bytes()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def tree_id(items):
    return sha(canonical(sorted(items, key=lambda item: item["path"])))


class Tree:
    def __init__(self, *private_paths):
        self.files = {}
        self.names = {}
        self.dirs = set()
        self.size = 0
        self.private = [str(p).encode() for p in private_paths if len(str(p)) > 6]

    def directory(self, path):
        rel = safe(path)
        for element in (*reversed(rel.parents), rel):
            if not element.parts:
                continue
            key = str(element)
            check(not any(p.casefold() in DENY or p.casefold().startswith(".venv") for p in element.parts), f"非运行目录 {key}")
            check(key not in self.files and self.names.setdefault(key.casefold(), key) == key,
                  f"文件目录冲突 {key}")
            self.dirs.add(key)

    def add(self, path, data, executable=False, *, locked_input=False):
        rel = safe(path)
        key = str(rel)
        if rel.parent.parts:
            self.directory(rel.parent)
        check(key.casefold() not in self.names, f"重复或大小写冲突 {key}")
        check(rel.name.casefold() not in DENY and rel.suffix.lower() not in FORBIDDEN,
              f"非运行文件 {key}")
        check(not any(s in data for s in self.private), f"本机路径进入 {key}")
        # 上游签入锁的二进制可能包含上游编译机的路径。仍逐文件检查本机路径。
        if not locked_input:
            check(not HOME_PATH.search(data), f"用户目录进入 {key}")
        if not locked_input or rel.suffix.lower() in {".json", ".html", ".js", ".mjs", ".cmd", ".py", ".toml", ""}:
            check(not PRIVATE.search(data), f"敏感信息 {key}")
        self.size += len(data)
        check(self.size <= MAX_EXPANDED and len(self.names) < MAX_FILES, "超出归档限额")
        self.names[key.casefold()] = key
        self.files[key] = (0o755 if executable else 0o644, data)

    def manifest(self):
        return ([{"path": p, "mode": 0o755, "type": "dir"} for p in sorted(self.dirs)]
                + [{"path": k, "mode": mode, "type": "file", "size": len(data), "sha256": sha(data)}
                   for k, (mode, data) in sorted(self.files.items())])

    def write(self, dest):
        keys = sorted(self.files.keys() | self.dirs)
        if dest.name.endswith(".zip"):
            with zipfile.ZipFile(dest, "x") as out:
                for key in keys:
                    folder = key in self.dirs
                    mode, data = self.files.get(key, (0o755, b""))
                    zi = zipfile.ZipInfo(key + ("/" if folder else ""), (1980, 1, 1, 0, 0, 0))
                    zi.create_system = 3
                    zi.external_attr = ((stat.S_IFDIR if folder else stat.S_IFREG) | mode) << 16
                    if folder:
                        zi.external_attr |= 0x10
                    out.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
        else:
            with (dest.open("xb") as raw,
                  gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=6) as stream,
                  tarfile.open(fileobj=stream, mode="w|", format=tarfile.PAX_FORMAT) as archive):
                for key in keys:
                    info = tarfile.TarInfo(key)
                    info.mode, data = self.files.get(key, (0o755, b""))
                    if key in self.dirs:
                        info.type = tarfile.DIRTYPE
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
        check(dest.stat().st_size <= MAX_ARCHIVE, "压缩包超过限额")


def check_archive(path, manifest, output=None):
    """按受信任的文件清单核对压缩流，在新建目录复原。"""
    expected = {row["path"]: row for row in manifest}
    check(len(manifest) == len(expected) <= MAX_FILES, "清单重复或超限")
    check(path.stat().st_size <= MAX_ARCHIVE, "压缩包超限")
    check(sum(item.get("size", 0) for item in manifest) <= MAX_EXPANDED, "内容超限")
    if output is not None:
        output.mkdir(parents=True, exist_ok=False)

    def entry(name, folder, mode, size, read_data):
        key = str(safe(name))
        row = expected.pop(key, None)
        check(row and row["type"] == ("dir" if folder else "file")
              and row.get("size", 0) == size and row["mode"] == mode, f"内容与清单冲突 {key}")
        if output is not None:
            dst = output / key
            if folder:
                dst.mkdir()
        if not folder:
            content = read_data()
            check(sha(content) == row["sha256"], f"文件摘要不一致 {key}")
            if output is not None:
                with dst.open("xb") as stream:
                    stream.write(content)
                dst.chmod(mode)

    if path.name.endswith(".zip"):
        with zipfile.ZipFile(path) as source:
            for zi in source.infolist():
                attr = zi.external_attr >> 16
                check(stat.S_ISDIR(attr) if zi.is_dir() else stat.S_ISREG(attr), "压缩包类型无效")
                entry(zi.filename.removesuffix("/"), zi.is_dir(), stat.S_IMODE(attr), zi.file_size,
                      lambda: source.read(zi))
    else:
        with tarfile.open(path, mode="r|gz") as source:
            for info in source:
                check(info.isfile() or info.isdir(), "归档不允许链接或设备")
                entry(info.name, info.isdir(), info.mode, info.size,
                      lambda: source.extractfile(info).read())
    check(not expected, "缺少清单中的文件")
