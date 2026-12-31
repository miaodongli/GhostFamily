"""Source smoke and historical 1.0.0/1.0.1 comparison. Current SPS packages use verify.py."""
import base64
import hashlib
import io
import json
import os
import math
from pathlib import Path
import struct
import subprocess
import tarfile
import tempfile
import zipfile

root = Path(__file__).resolve().parents[1]
version = json.loads((root / "sps.json").read_text())["version"]
evidence = root / "dist" / f"verification-{version}"
old = root / "dist/ghostftir-1.0.0.tar.gz"
candidate = root / f"dist/ghostftir-{version}.tar.gz"


def digest(f):
    return hashlib.file_digest(f, "sha256").hexdigest()


def inspect(path):
    with path.open("rb") as f:
        print(path.name, digest(f))
    with tarfile.open(path, "r:gz") as archive:
        return {m.name: (m.mode, digest(archive.extractfile(m)) if m.isfile() else None)
                for m in archive}


def run(plugin, work, op, params, *, interpreter=None):
    work.mkdir()
    (work / "request.json").write_text(json.dumps(dict(operation=op, params=params)))
    env = dict(HOME=str(work), MPLCONFIGDIR=str(work / "mpl"), MPLBACKEND="Agg",
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", LANG="C.UTF-8")
    if os.name == "nt":
        env.update(SystemRoot=os.environ["SystemRoot"], USERPROFILE=str(work), TEMP=str(work), TMP=str(work))
    subprocess.run([interpreter or plugin / "python/bin/python3.11", "-I", "-B", "-X", "utf8", plugin / "runner.py"],
                   env=env, cwd=work, check=True, timeout=45)
    response = json.loads((work / "response.json").read_bytes())
    assert "error" not in response, response.get("error")
    assert response["engine"] == "0.2.0"
    return response


def smoke(plugin, work, *, interpreter=None):
    x = list(range(400, 4001, 2))
    y = [0.1 + 0.6 * math.exp(-((v - 1738) / 15) ** 2) + 0.4 * math.exp(-((v - 1512) / 22) ** 2) for v in x]
    raw = dict(id="A", x=x, y=y, unit="absorbance", meta={"source_sha256": "0" * 64}, history=[])
    result = run(plugin, work / "peaks", "peaks", dict(raw=raw, config={"peaks": {"min_spacing": 20}}), interpreter=interpreter)
    sample = result["sample"]
    positions = [p["position"] for p in sample["peaks"] if p["selected"]]
    assert sorted(positions) == [1512, 1738], positions
    assert sample["config"]["peaks"]["min_spacing"] == 20
    print("synthetic peaks", positions, "spacing", sample["config"]["peaks"]["min_spacing"])
    for fmt in ("csv", "png", "xlsx"):
        params = dict(samples=[dict(raw=raw, analysis=sample)], format=fmt, table="peaks", view="raw")
        data = base64.b64decode(run(plugin, work / fmt, "export", params, interpreter=interpreter)["content"])
        if fmt == "png":
            assert data[:8] == b"\x89PNG\r\n\x1a\n" and b"IEND" in data[-12:]
            assert min(struct.unpack(">II", data[16:24])) > 0
        elif fmt == "xlsx":
            with zipfile.ZipFile(io.BytesIO(data)) as book:
                assert book.testzip() is None
                sheets = b"".join(book.read(n) for n in book.namelist() if n.startswith("xl/worksheets/"))
                assert b"1738" in sheets and b"1512" in sheets
        else:
            assert b"1738" in data and b"1512" in data
        print(fmt, len(data), "bytes")


if __name__ == "__main__":
    evidence.mkdir(exist_ok=True)
    a, b = inspect(old), inspect(candidate)
    assert a.keys() == b.keys()
    changes = sorted(k for k in a if a[k] != b[k])
    assert changes == ["index.html", "sps.json"], changes
    print(len(a), "entries, changed", changes)
    with tarfile.open(old) as archive:
        (evidence / "old.html").write_bytes(archive.extractfile("index.html").read())
        manifest = json.load(archive.extractfile("sps.json"))
        manifest["version"] = version
        assert manifest == json.loads((root / "sps.json").read_text())
    with tempfile.TemporaryDirectory(dir=evidence) as tmp:
        work = Path(tmp)
        plugin = work / "plugin"
        with tarfile.open(candidate) as archive:
            archive.extractall(plugin, filter="data")
        assert (plugin / "sps.json").read_bytes() == (root / "sps.json").read_bytes()
        html = (plugin / "index.html").read_bytes()
        assert html == (root / "dist/index.html").read_bytes()
        assert (root / "v1.js").read_bytes() in html
        (evidence / "candidate.html").write_bytes(html)
        print("index.html", hashlib.sha256(html).hexdigest())
        smoke(plugin, work)
