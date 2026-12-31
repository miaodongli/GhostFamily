"""审计将要提交或推送的 Git 对象。只显示路径和行号，不显示匹配的凭据。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess


def git(*args):
    return subprocess.check_output(["git", *args])


BAD_DIR = {
    "node_modules", "dist", ".validation", "build", ".gf-local", ".python",
    "artifacts", "__pycache__", "manual", ".env", "private", "handoffs",
}
TEXT = {".py", ".mjs", ".js", ".ts", ".tsx", ".css", ".md", ".toml", ".yml",
        ".lock", ".sh", ".json", ".ps1", ".cmd", ".yaml"}
NAMES = {"LICENSE", "run", ".gitignore", ".gitattributes", ".python-version"}
SECRET = re.compile(
    r"(?i)(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-[A-Za-z0-9_-]{22,}|AKIA[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|"
    r"https?://[^\s/]+:[^\s/]+@|(?:api[_-]?key|password|secret|access[_-]?token)"
    r"\s*[:=]\s*['\"][^'\"\s]{10,}|data:image/\w+;base64,[\w+/]{60})"
)
HOME = re.compile(r"(?i)(?:/home/[a-z0-9_.-]+/|/mnt/[a-z]/|/Users/[\w.-]+/|[a-z]:\\+users\\+[\w.-]+)")
DATA = re.compile(r"(?i)\.(?:vg[dp]|vms|npl|spa|spc|jdx|csv|xlsx?|pdf|png|bmp|zip|gz|pyc|pem|key)(?:\.|$)")


def inspect(path, data):
    p = PurePosixPath(path)
    if p.name.casefold() == "agents.md" or any(
        x.casefold() in BAD_DIR or x.startswith((".venv", ".env")) for x in p.parts
    ):
        yield "private directory"
    launcher = p.parts[:2] == ("tools", "launcher") and p.suffix == ".c"
    if DATA.search(p.name) or (p.suffix not in TEXT and p.name not in NAMES and not launcher
                               and not (p.parent == PurePosixPath("licenses") and p.suffix == ".txt")):
        yield "unknown file type"
    if p.suffix == ".json" and p.name not in {
        "sps.json", "package.json", "package-lock.json", "formats.json", "tsconfig.json",
        "edges.json", "runtimes.json",
    }:
        yield "unreviewed JSON"
    if len(data) > 2_000_000 or b"\0" in data:
        yield "binary or oversized"
    for number, line in enumerate(data.decode("utf-8").splitlines(), 1):
        if SECRET.search(line):
            yield f"credential or embedded image, line {number}"
        if HOME.search(re.sub(r"https?://[^\s)]+", "", line)):
            yield f"local path, line {number}"


def check(tree=None):
    if tree:
        rows = git("ls-tree", "-rz", tree)
    else:
        rows = git("ls-files", "-sz")
    result = []
    errors = []
    for entry in rows.split(b"\0"):
        if not entry:
            continue
        head, raw = entry.split(b"\t", 1)
        mode, second, third = head.decode("ascii").split()
        path = raw.decode()
        if mode not in ("100644", "100755") or (not tree and third != "0"):
            errors.append((path, "link, submodule or conflict"))
            continue
        blob = git("cat-file", "blob", third if tree else second)
        result.append((path, len(blob), hashlib.sha256(blob).hexdigest()))
        errors.extend((path, problem) for problem in inspect(path, blob))
    if errors:
        raise SystemExit("\n".join(f"{k} {v}" for k, v in errors))
    print(f"{tree or 'index'}: {len(result)} text files, {sum(r[1] for r in result)} bytes")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tree")
    parser.add_argument("--record", type=Path)
    args = parser.parse_args()
    report = check(args.tree)
    if args.record:
        args.record.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
