"""在全新浏览器配置里测试已构建页面，只交付合成输入。"""
from pathlib import Path
import os
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def verify(plugin):
    if not plugin.isidentifier():
        raise ValueError("Invalid plugin")
    root = HERE.parents[1] / plugin / "sps-plugin"
    driver = HERE / "node_modules/playwright-core"
    if not driver.is_dir():
        raise SystemExit("Run npm ci in tools/verification first")
    env = dict(os.environ, SPS_PLAYWRIGHT=str(driver))
    if not env.get("TEST_CHROME"):
        env.setdefault("GHOST_BROWSER", "chrome")
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    subprocess.run([npm, "run", "test:browser"], cwd=root,
                   env=env, check=True, timeout=240)


if __name__ == "__main__":
    verify(sys.argv[1])
