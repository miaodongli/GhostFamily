"""Run one job in the interpreter initialized by the native entry."""
import os
from pathlib import Path
import runpy
import sys


def offline(event, args):
    # Python-level guard against accidental calls (e.g. platform or font discovery).
    # Only the host enforces OS isolation for extension modules.
    if event in {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn"}:
        raise FileNotFoundError("External programs are unavailable in an SPS job")
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
                 "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo"}:
        raise PermissionError("Network unavailable in an SPS job")


def main():
    root = Path(__file__).resolve().parent
    job = Path.cwd()
    if not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode:
        raise RuntimeError("Expected isolated CPython")
    if not sys.path or not all(Path(p).resolve().is_relative_to(root / "python") for p in sys.path):
        raise RuntimeError("Unexpected Python search path")
    for subdir in ("home", "tmp"):
        (job / subdir).mkdir(exist_ok=True)
    home, tmp = str(job / "home"), str(job / "tmp")
    os.environ.update(HOME=home, USERPROFILE=home, TMPDIR=tmp, TEMP=tmp, TMP=tmp,
                      MPLCONFIGDIR=str(job / "mpl"), MPLBACKEND="Agg",
                      XDG_CACHE_HOME=tmp, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
                      VECLIB_MAXIMUM_THREADS="1")
    sys.addaudithook(offline)
    runpy.run_path(str(root / "runner.py"), run_name="__main__")


if __name__ == "__main__":
    main()
