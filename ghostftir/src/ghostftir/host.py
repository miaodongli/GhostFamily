"""平台差异集中在本模块。任务管理只由独立 CLI 使用。"""
import os
from pathlib import Path
import tempfile


def publish_new(temporary: Path, destination: Path):
    # 临时文件和目标在同一目录。竞争创建时必须失败，不能覆盖后来出现的文件。
    if os.name == "nt":
        os.rename(temporary, destination)
    else:
        os.link(temporary, destination)


def task_backend():
    if os.name == "nt":
        from . import _windows as backend
    else:
        from . import _posix as backend
    return backend


def task_root() -> Path:
    base = Path(os.getenv("XDG_RUNTIME_DIR") or tempfile.gettempdir()).resolve()
    return base / task_backend().private_name()
