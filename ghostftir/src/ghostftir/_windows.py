"""原生 Windows CLI。私有目录、任务互斥和取消均不需要 WSL。"""
from contextlib import contextmanager
import _thread
import ctypes as c
from ctypes import wintypes as w
from functools import lru_cache
import stat
import sys
import tempfile
import threading


def _api(library, name, result, *args):
    func = getattr(library, name)
    func.restype, func.argtypes = result, args
    return func


_kernel = c.WinDLL("kernel32", use_last_error=True)
_security = c.WinDLL("advapi32", use_last_error=True)
_close = _api(_kernel, "CloseHandle", w.BOOL, w.HANDLE)
_free = _api(_kernel, "LocalFree", c.c_void_p, c.c_void_p)
_mutex = _api(_kernel, "CreateMutexW", w.HANDLE, c.c_void_p, w.BOOL, w.LPCWSTR)
_wait = _api(_kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
_release = _api(_kernel, "ReleaseMutex", w.BOOL, w.HANDLE)
_open_thread = _api(_kernel, "OpenThread", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_cancel_io = _api(_kernel, "CancelSynchronousIo", w.BOOL, w.HANDLE)
_get_security = _api(_security, "GetFileSecurityW", w.BOOL, w.LPCWSTR,
                     w.DWORD, c.c_void_p, w.DWORD, c.POINTER(w.DWORD))
_to_sddl = _api(_security, "ConvertSecurityDescriptorToStringSecurityDescriptorW",
                w.BOOL, c.c_void_p, w.DWORD, w.DWORD, c.POINTER(w.LPWSTR), c.c_void_p)


def private_name():
    return "ghostftir-private"


def _descriptor(path):
    # 比较所有者和实际 DACL，不能用 Windows st_mode 推断当前用户独占。
    security = 0x1 | 0x4  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    size = w.DWORD()
    _get_security(str(path), security, None, 0, c.byref(size))
    if not size.value:
        raise c.WinError(c.get_last_error())
    buf = c.create_string_buffer(size.value)
    if not _get_security(str(path), security, buf, size, c.byref(size)):
        raise c.WinError(c.get_last_error())
    result = w.LPWSTR()
    if not _to_sddl(buf, 1, security, c.byref(result), None):
        raise c.WinError(c.get_last_error())
    try:
        return result.value
    finally:
        _free(result)


@lru_cache(maxsize=1)
def _expected_descriptor():
    # 自 3.11.10 / 3.12.7 起，Windows 上的 mkdir(0700) 使用显式私有 ACL。
    v = sys.version_info[:3]
    if v < (3, 11, 10) or (3, 12, 0) <= v < (3, 12, 7):
        raise PermissionError("需要支持 Windows 私有目录的 Python")
    with tempfile.TemporaryDirectory(prefix="ghostftir-check-") as folder:
        return _descriptor(folder)


def is_private(path):
    info = path.lstat()
    return (stat.S_ISDIR(info.st_mode)
            and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and _descriptor(path) == _expected_descriptor())


_local = threading.local()


@contextmanager
def exclusive(owner, *, wait=True):
    # Windows 无法可靠删除仍由多个进程打开的 owner 文件。使用任务随机 ID
    # 命名内核互斥量。进程崩溃后由系统移交，保留 active 标志供恢复。
    key = owner.parent.name
    if not hasattr(_local, "held"):
        _local.held = set()
    if key in _local.held:
        raise BlockingIOError
    handle = _mutex(None, False, "Global\\GhostFTIR-" + key)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        status = _wait(handle, 0xFFFFFFFF if wait else 0)
        if status == 258:  # WAIT_TIMEOUT
            raise BlockingIOError
        if status not in (0, 0x80):  # WAIT_OBJECT_0 / WAIT_ABANDONED
            raise c.WinError(c.get_last_error())
        _local.held.add(key)
        try:
            yield
        finally:
            _local.held.remove(key)
            _release(handle)
    finally:
        _close(handle)


@contextmanager
def watch(cancelled):
    # 需要同时打断 Python 运算和阻塞的管道读。观察线程只存在于当前命令。
    stop = threading.Event()
    thread = _open_thread(0x0001, False, threading.get_native_id())
    if not thread:
        raise c.WinError(c.get_last_error())

    def monitor():
        while not stop.wait(.1):
            if cancelled.exists():
                _thread.interrupt_main()
                _cancel_io(thread)
                return

    observer = threading.Thread(target=monitor, name="ghostftir-cancel", daemon=True)
    try:
        observer.start()
        try:
            if cancelled.exists():
                raise KeyboardInterrupt
            yield
            if cancelled.exists():
                raise KeyboardInterrupt
        except Exception:
            if cancelled.exists():
                raise KeyboardInterrupt from None
            raise
    finally:
        stop.set()
        if observer.ident is not None:
            observer.join()
        _close(thread)
