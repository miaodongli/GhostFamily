"""Unix 独立 CLI 的目录、文件锁及可中断的前台等待。"""
from contextlib import contextmanager
import fcntl
import os
import signal
import stat


def private_name():
    return f"ghostftir-{os.getuid()}"


def is_private(path):
    info = path.lstat()
    return (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077)


@contextmanager
def exclusive(owner, *, wait=True):
    with owner.open("rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


@contextmanager
def watch(cancelled):
    def check(*_):
        if cancelled.exists():
            signal.setitimer(signal.ITIMER_REAL, 0)
            raise KeyboardInterrupt

    previous = signal.signal(signal.SIGALRM, check)
    try:
        check()
        signal.setitimer(signal.ITIMER_REAL, .15, .15)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
