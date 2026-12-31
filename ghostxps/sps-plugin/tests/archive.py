"""Historical 0.1.0 archive only. For current native packages use tools/packaging/verify.py."""

import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dist = root / "dist"
manifest = json.loads((root / "sps.json").read_bytes())
pkg = json.loads((root / "package.json").read_bytes())
assert manifest["version"] == pkg["version"]
assert manifest["id"] == "ghostxps" and manifest["protocol"] == {"min": 1, "max": 1}
assert manifest["permissions"] == ["input", "compute", "output"]
ops = [op["id"] for op in manifest["operations"]]
assert len(set(ops)) == len(ops)
archive = dist / f"ghostxps-{manifest['version']}.tar.gz"
with archive.open("rb") as f:
    digest = hashlib.file_digest(f, "sha256").hexdigest()
catalog = json.loads((dist / "catalog.json").read_bytes())
assert (
    len(catalog) == 1
    and catalog[0]["sha256"] == digest
    and catalog[0]["size"] == archive.stat().st_size
)
built = datetime.fromtimestamp(archive.stat().st_mtime, UTC).isoformat(
    timespec="seconds"
)
print(archive, digest, archive.stat().st_size, built, flush=True)
with tempfile.TemporaryDirectory(dir=dist / "verification") as stage:
    package = Path(stage)
    with tarfile.open(archive) as tar:
        all_files = set()
        total = 0
        for m in tar:
            p = Path(m.name)
            assert m.isfile() or m.isdir()
            assert not p.is_absolute() and ".." not in p.parts and p not in all_files
            assert not any(
                v in p.parts
                for v in ("tests", "test", "__pycache__", ".venv", "node_modules")
            )
            assert p.suffix not in (".vms", ".vgd", ".vgp", ".npl", ".pyc")
            all_files.add(p)
            total += m.size
        assert len(all_files) < 100000 and total < 1 << 30
        tar.extractall(package, filter="data")
    for key in ("run", "sps.json", "index.html", "runner.py", "python/bin/python3.11"):
        assert (package / key).is_file()
    assert os.access(package / "run", os.X_OK)
    assert os.access(package / "python/bin/python3.11", os.X_OK)
    assert not any(p.is_symlink() for p in package.rglob("*"))
    assert (package / "sps.json").read_bytes() == (root / "sps.json").read_bytes()
    assert (package / "runner.py").read_bytes() == (root / "runner.py").read_bytes()
    # The legacy shell entry is frozen in the P6 commit. Current packages compile run.
    assert hashlib.sha256((package / "run").read_bytes()).hexdigest() == (
        "2923b3a209da6beb2a847f481c70632b16d22f8d1f796ab5df4c39cf7408ad88"
    )
    html = (package / "index.html").read_text()
    assert (
        html == (dist / "index.html").read_text()
        and (root / "v1.js").read_text() in html
    )
    assert all(
        s not in html
        for s in [
            "<script src",
            "fetch(",
            "localBridge(",
            "/home/",
            "模拟样品",
            "合成数据",
            "工作台布局原型",
            'data-act="agent"',
        ]
    )
    print(
        "Package",
        len(all_files),
        "entries",
        total,
        "unpacked bytes;",
        len(ops),
        "operations",
        flush=True,
    )
    subprocess.run(
        ["node", "--test", "tests/project.test.mjs"],
        cwd=root,
        env={**os.environ, "GHOSTXPS_PACKAGE": stage},
        check=True,
        timeout=300,
    )
stats = {
    "id": "ghostxps",
    "version": manifest["version"],
    "archive": str(archive),
    "bytes": archive.stat().st_size,
    "sha256": digest,
    "built_utc": built,
    "entries": len(all_files),
    "unpacked": total,
    "operations": ops,
    "sdk_sha256": hashlib.sha256((root / "v1.js").read_bytes()).hexdigest(),
}
(dist / "verification" / "artifact.json").write_text(json.dumps(stats, indent=2) + "\n")
print("PASS: packaged worker and integrity", flush=True)
