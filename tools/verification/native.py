"""原生运行器和本机隔离副本使用相同的验收入口。"""
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
HOSTS = {
    "ubuntu-24.04": ("linux", "x86_64"),
    "windows-2025": ("win32", "amd64"),
    "macos-15": ("darwin", "arm64"),
}


def run(*cmd, cwd):
    print(">", " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, timeout=360)


def verify(name, target):
    package = (ROOT / name).resolve(strict=True)
    if package.parent != ROOT or not name.isidentifier():
        raise ValueError("invalid project")
    actual = sys.platform, platform.machine().lower()
    print(name, actual, platform.python_version(), flush=True)
    version = (package / ".python-version").read_text(encoding="utf-8").strip()
    if actual != HOSTS[target] or platform.python_version() != version:
        raise RuntimeError("Wrong interpreter or native platform")
    if os.getenv("GITHUB_ACTIONS") and any(
        p != package and (p / "sps-plugin").exists() for p in ROOT.glob("ghost*")
    ):
        raise RuntimeError("Expected an isolated checkout")
    env = package / ".venv"
    if env.exists() or env.is_symlink() or os.environ.get("UV_PROJECT_ENVIRONMENT"):
        raise RuntimeError("Use a new checkout, leave existing environments intact")
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    verify = ROOT / "tools/verification"
    run(sys.executable, "-I", "-B", "-m", "unittest", "discover", "-s", verify, cwd=ROOT)
    for checker in ("boundaries.py", "locks.py"):
        run(sys.executable, "-I", "-B", verify / checker, package, cwd=ROOT)
    run("uv", "sync", "--locked", "--no-editable", "--python", sys.executable, cwd=package)
    run("uv", "pip", "check", "--python", python, cwd=package)
    run(python, "-I", "-B", "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider", cwd=package)
    plugin = package / "sps-plugin"
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if (plugin / "package-lock.json").is_file():
        run(npm, "ci", "--no-audit", "--no-fund", cwd=plugin)
    run(npm, "run", "build", cwd=plugin)
    run(python, "-I", "-B", "-X", "utf8", "tests/native.py", cwd=plugin)
    run(npm, "ci", "--no-audit", "--no-fund", "--ignore-scripts", cwd=verify)
    run(python, "-I", "-B", "-X", "utf8", verify / "gui.py", name, cwd=ROOT)


if __name__ == "__main__":
    verify(*sys.argv[1:])
