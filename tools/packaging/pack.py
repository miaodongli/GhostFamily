"""由插件自己的发行配置选择构建器。默认只读已缓存输入，不联网。"""
import argparse
import importlib
from pathlib import Path
import re
import tomllib


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("fetch", "build"))
    parser.add_argument("project", type=Path)
    parser.add_argument("--target", required=True)
    parser.add_argument("--variant", choices=("standalone", "sps"), default="standalone")
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--revision", help="从 git archive 解出的隔离源码需要明确指定原提交")
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    recipe = tomllib.loads((project / "release/build.toml").read_text(encoding="utf-8"))
    version = recipe["packager"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        parser.error("非法打包器版本")
    if args.command == "build" and args.output is None:
        parser.error("请给候选包指定新的输出目录 --output")
    module = importlib.import_module("v" + version.replace(".", "_") + ".build")
    module.execute(args, project, recipe)


if __name__ == "__main__":
    main()
