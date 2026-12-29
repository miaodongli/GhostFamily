"""Short-lived, user-private task storage for the standalone entry point."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import gzip
import json
from pathlib import Path
import re
import secrets

import numpy as np

from .core import AnalysisError, Spectrum
from .host import task_backend, task_root

_backend = task_backend()


def _root():
    root = task_root()
    root.mkdir(mode=0o700, exist_ok=True)
    return _private(root)


def _private(path):
    if not _backend.is_private(path):
        raise AnalysisError("unsafe_task", "需要当前用户独占的任务目录")
    return path


def _owns(owner, token):
    return not owner.is_symlink() and owner.is_file() and owner.read_bytes() == token.encode("ascii")


def start():
    recover()
    task = secrets.token_hex(16)
    path = _root() / task
    path.mkdir(mode=0o700)
    (path / "owner").write_text(task)
    return task


def recover():
    """Only reclaim interrupted commands. An idle multi-turn task stays valid."""
    for path in _root().iterdir():
        if not re.fullmatch(r"[0-9a-f]{32}", path.name):
            continue
        try:
            owner = _private(path) / "owner"
            if not (path / "active").is_file():
                continue
            with _backend.exclusive(owner, wait=False):
                if _owns(owner, path.name) and (path / "active").is_file():
                    Task(path).close()
        except (OSError, AnalysisError):
            continue


def _plain(value):
    if isinstance(value, Spectrum):
        return {"_spectrum": 1, "x": value.x, "y": value.y, "kind": value.kind,
                "name": value.name, "meta": value.meta, "history": value.history}
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError("invalid task data")


def _restore(obj):
    if obj.pop("_spectrum", None) == 1:
        return Spectrum(**obj)
    return obj


class Task:
    def __init__(self, root):
        self.path = root

    def latest(self):
        return max((int(f.name.split(".")[0]) for f in self.path.glob("[0-9]*.json.gz")),
                   default=0)

    def read(self, version=None):
        if version is None:
            version = self.latest()
        if type(version) is not int or version < 1:
            raise AnalysisError("invalid_version", "任务内没有这个版本")
        path = self.path / f"{version}.json.gz"
        if not path.is_file():
            raise AnalysisError("missing_version", "指定版本已清理或不存在")
        with gzip.open(path, "rt", encoding="utf8") as fp:
            return json.load(fp, object_hook=_restore)

    def save(self, result):
        version = self.latest() + 1
        result["version"] = version
        tmp = self.path / "pending"
        try:
            with gzip.open(tmp, "wt", compresslevel=1, encoding="utf8") as fp:
                json.dump(result, fp, ensure_ascii=False, allow_nan=False,
                          default=_plain, separators=(",", ":"))
            tmp.replace(self.path / f"{version}.json.gz")
        finally:
            tmp.unlink(missing_ok=True)
        return version

    def close(self):
        for item in self.path.iterdir():
            if re.fullmatch(r"(?:[0-9]+\.json\.gz|preview-[0-9a-f]+\.png|pending|active|cancel)", item.name):
                item.unlink()
        (self.path / "owner").unlink()
        self.path.rmdir()


def _task_path(token):
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        raise AnalysisError("invalid_task", "任务编号无效")
    return _root() / token


def cancel(token):
    """Notify a running worker before waiting for its lock."""
    path = _task_path(token)
    notified = False
    try:
        owner = _private(path) / "owner"
        if not _owns(owner, token):
            raise AnalysisError("invalid_task", "任务标记无效")
        (path / "cancel").touch()
        notified = True
        with _backend.exclusive(owner):
            if _owns(owner, token):
                Task(path).close()
    except FileNotFoundError:
        # 工作进程可能已收到取消请求并完成清理。
        if notified and not path.exists():
            return
        raise AnalysisError("missing_task", "任务已结束或不存在") from None


@contextmanager
def _locked(path):
    try:
        owner = _private(path) / "owner"
        with _backend.exclusive(owner):
            if not _owns(owner, path.name):
                raise AnalysisError("missing_task", "任务已结束或不存在")
            yield owner
    except FileNotFoundError:
        if path.exists():
            raise
        raise AnalysisError("missing_task", "任务已结束或不存在，需重新分析") from None


@contextmanager
def open_task(token, *, watch=False):
    path = _task_path(token)
    with _locked(path) as owner:
        active = path / "active"
        task = Task(path)
        if active.exists():
            task.close()
            raise AnalysisError("interrupted_task", "上一次任务意外中止，已清理临时结果")
        (path / "pending").unlink(missing_ok=True)
        active.touch()
        try:
            with _backend.watch(path / "cancel") if watch else nullcontext():
                yield task
        except (KeyboardInterrupt, SystemExit):
            if owner.exists():
                task.close()
            raise
        except (AnalysisError, ValueError, TypeError, KeyError, OSError):
            # An invalid instruction can be corrected within the same task.
            raise
        except BaseException:
            if owner.exists():
                task.close()
            raise
        finally:
            active.unlink(missing_ok=True)
