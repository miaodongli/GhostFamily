"""保留本插件的 Python 构建入口，向版本化打包工具传递已验证的项目路径。"""
import argparse
from pathlib import Path
import subprocess

project = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, default=project)
    parser.add_argument("--variant", choices=("sps", "standalone", "both"), default="sps")
    args, options = parser.parse_known_args()
    if args.project.resolve(strict=True) != project:
        parser.error("只允许打包当前插件")
    tools = project.parent / "tools/packaging"
    subprocess.run(["uv", "run", "--locked", "--directory", tools, "python", "-B",
                    "candidates.py", project, "--variant", args.variant, *options], check=True)


if __name__ == "__main__":
    main()
