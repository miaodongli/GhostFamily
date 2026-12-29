"""只用现场生成的工作目录验证真实 worker，历史归档对比另行执行。"""
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
subprocess.run(["node", "--test", *sorted((root / "tests").glob("*.test.mjs"))],
               check=True, cwd=root, timeout=90)
with tempfile.TemporaryDirectory(prefix="FTIR 合成 ") as tmp:
    smoke = runpy.run_path(str(root / "tests" / "verify_archive.py"))["smoke"]
    smoke(root, Path(tmp), interpreter=sys.executable)
