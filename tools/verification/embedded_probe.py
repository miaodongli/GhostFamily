"""仅供临时副本替换 runner.py 的测试探针，不进入任何发行包。"""
import importlib
import importlib.metadata as md
import json
import os
from pathlib import Path
import sys
import tempfile
import time

request = json.loads(Path("request.json").read_bytes())
if request["operation"] == "crash":
    raise SystemExit(37)
if request["operation"] == "wait":
    Path("ready").touch()
    time.sleep(120)
    raise SystemExit(38)


def mime_access():
    if sys.platform != "darwin":
        return "not_applicable"
    # Confirm which access the profile permits. No bytes or path names leave this test.
    import mimetypes
    visible = False
    for filename in mimetypes.knownfiles:
        if os.path.isfile(filename):
            visible = True
            try:
                with open(filename, "rb"):
                    pass
            except OSError as err:
                return {"visible": True, "readable": False, "errno": err.errno}
    return {"visible": visible, "readable": visible}

root = Path(__file__).resolve().parent
prefix = root / "python"
assert sys.flags.isolated and sys.flags.ignore_environment and sys.flags.no_site
assert sys.flags.no_user_site and sys.dont_write_bytecode and sys.flags.utf8_mode
assert Path(sys.executable).resolve().parent == root
assert Path(sys.prefix) == Path(sys.base_prefix) == prefix
assert all(Path(p).resolve().is_relative_to(prefix) for p in sys.path)
assert all(Path(os.environ[k]).is_relative_to(Path.cwd()) for k in ("HOME", "MPLCONFIGDIR", "TMPDIR"))
assert os.environ["MPLBACKEND"] == "Agg"
assert os.environ["OPENBLAS_NUM_THREADS"] == os.environ["OMP_NUM_THREADS"] == "1"
assert importlib.util.find_spec("foreign_job_module") is None
for event in ("socket.connect", "subprocess.Popen"):
    try:
        sys.audit(event)
    except OSError:
        continue
    raise AssertionError(event)
plugin = importlib.import_module(request["params"]["plugin"])
for module in ("numpy", "scipy.optimize", "matplotlib"):
    importlib.import_module(module)
for module in list(sys.modules.values()):
    if location := getattr(module, "__file__", None):
        assert Path(location).resolve().is_relative_to(root), module.__name__
assert not any(d.name.lower() in {"pip", "uv", "pytest", "setuptools", "wheel", "ruff", "ziglang"}
               for d in md.distributions())
def link_capability():
    # Reproduce the old file-publication step only in this synthetic job.
    # No link to an installed file or any path outside the job is attempted.
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        source = Path(tmp) / "closed.tmp"
        source.write_bytes(b"sample")
        try:
            os.link(source, Path(tmp) / "result.png")
        except OSError as err:
            return {"available": False, "errno": err.errno}
        return {"available": True}


result = {"engine": plugin.__version__, "python": sys.version.split()[0],
          "jobHardLink": link_capability(),
          "systemMime": mime_access(),
          "packages": {item: md.version(item) for item in request["params"]["packages"]}}
Path("response.json").write_text(json.dumps(result), encoding="utf-8")
