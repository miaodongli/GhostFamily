"""创建合成 VAMAS，比较 CLI、API 与插件操作。"""
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
for script in ("synthetic.py", "cli.py"):
    subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", root / "tests" / script],
                   check=True, cwd=root, timeout=160)
subprocess.run(["node", "--test", "tests/project.test.mjs"],
               env={**os.environ, "GHOSTXPS_PYTHON": sys.executable},
               check=True, cwd=root, timeout=240)
