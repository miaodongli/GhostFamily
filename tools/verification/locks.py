"""核对 uv 锁和兼容输出。生产依赖仅来自插件自身，不读取开发机 site-packages。"""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import tomllib


def exported(project, *, development=False):
    args = ["uv", "export", "--locked", "--no-emit-project", "--no-hashes",
            "--no-annotate", "--no-header", "--all-groups" if development else "--no-default-groups"]
    data = subprocess.check_output(args, cwd=project, text=True, encoding="utf-8")
    lines = data.strip().splitlines()
    if not lines or any("==" not in line or "://" in line or line.startswith("-") for line in lines):
        raise ValueError("只接受版本锁定的发行包")
    return "\n".join(lines) + "\n"


def check(project, write=False):
    project = project.resolve()
    lock = tomllib.loads((project / "uv.lock").read_text(encoding="utf-8"))
    local = [d["name"] for d in lock["package"] if d["source"].get("editable") == "."]
    if local != [project.name]:
        raise ValueError("项目与锁不匹配")
    for dep in lock["package"]:
        if dep["name"] in local:
            continue
        if dep["source"] != {"registry": "https://pypi.org/simple"}:
            raise ValueError(f"外部路径或非批准的依赖来源 {dep['name']}")
    subprocess.run(["uv", "lock", "--check"], cwd=project, check=True)
    for filename, development in [
        ("requirements-ubuntu-py311.lock", False), ("requirements-dev.lock", True)
    ]:
        content = exported(project, development=development)
        path = project / filename
        if write:
            path.write_text(content, encoding="utf-8", newline="\n")
        elif path.read_text(encoding="utf-8") != content:
            raise ValueError(f"兼容清单与锁不一致 {filename}")
        print(project.name, filename, len(content.splitlines()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("project", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    check(args.project, args.write)
