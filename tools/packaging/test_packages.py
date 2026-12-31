import tempfile
import unittest
from pathlib import Path

import candidates
from v1_0_0.build import component_id
from v1_0_0.inputs import Asset, digest, sha
from v1_0_0.tree import Tree, check_archive, tree_id


class Packages(unittest.TestCase):
    def test_requested_variants_are_mandatory(self):
        for name in ("standalone", "sps"):
            self.assertEqual(candidates.variants(name), (name,))
        self.assertEqual(candidates.variants("both"), ("standalone", "sps"))
        with self.assertRaises(ValueError):
            candidates.variants("unknown")

    def test_paths(self):
        for name in ("../input", "/tmp/data", "drive:a", "a\\b", "a//b", "test/data",
                     "site/a.VGD", "foo.png.vms", ".env", "site/user.pth", "NUL.txt",
                     "one/.venv/input", "one/.venv-uv/app", "one/.sps-installed.json", "one/tool.whl"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Tree().add(name, b"unexpected")
        t = Tree()
        t.add("bin/entry", b"api")
        for name in ("bin/entry", "bin", "BIN/main", "bin/entry/main"):
            with self.assertRaises(ValueError):
                t.add(name, b"other")
        with self.assertRaises(ValueError):
            Tree("/private/trial").add("run", b"/private/trial/app")
        with self.assertRaises(ValueError):
            Tree().add("run", b"ghp_" + b"x" * 35)
        for sample in (b"/home/" + b"developer/src", b"C:\\Users\\" + b"temp\\app",
                       b"/Users/" + b"author/venv", b"/mnt/" + b"c/src"):
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                Tree().add("index.html", sample)

    def test_successful_exit_cannot_mask_missing_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError, "sps"):
                candidates.check_output(Path(d), "ghostdemo", "windows-x64", "sps", "a" * 40,
                                        verify=True, gui=True)

    def test_sps_requires_native_executable_for_exact_platform(self):
        from sps_contract import validate_entry
        for target in ("windows-x64", "linux-x64", "macos-arm64"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                validate_entry(target, b"#!/bin/sh\nexit 0\n")
        pe = bytearray(192)
        pe[:2], pe[60], pe[64:70], pe[88:90] = b"MZ", 64, b"PE\0\0\x64\x86", b"\x0b\x02"
        validate_entry("windows-x64", pe)
        with self.assertRaises(ValueError):
            validate_entry("linux-x64", pe)
        pe[87] = 0x20
        with self.assertRaises(ValueError):
            validate_entry("windows-x64", pe)

    def test_reproducibility_and_tamper(self):
        t = Tree()
        t.add("run", b"abc", True)
        t.add("demo/file", b"test")
        manifest = t.manifest()
        self.assertEqual(tree_id(manifest), tree_id(list(reversed(manifest))))
        wrong = [dict(row) for row in manifest]
        wrong[-1]["mode"] = 0o600
        self.assertNotEqual(tree_id(manifest), tree_id(wrong))
        with tempfile.TemporaryDirectory() as d:
            for ext in (".tar.gz", ".zip"):
                a, b = (Path(d) / (s + ext) for s in "ab")
                t.write(a)
                t.write(b)
                self.assertEqual(digest(a), digest(b))
                check_archive(a, manifest)
                with self.assertRaises(ValueError):
                    check_archive(a, wrong)
                with self.assertRaises(ValueError):
                    check_archive(b, manifest[:-1])

    def test_component_identity(self):
        identity = ["linux-x64", "3.11.15+20260728", "cp311", sha(b"source")]
        full = [{"path": "lib/a", "mode": 0o644, "sha256": sha(b"payload")},
                {"path": "lib/b", "mode": 0o755, "sha256": sha(b"other")}]
        a = component_id(*identity, full)
        self.assertEqual(a, component_id(*identity, full[::-1]))
        for index, value in enumerate(["windows-x64", "3.11.15+other", "cp312", sha(b"other")]):
            identity2 = identity.copy()
            identity2[index] = value
            self.assertNotEqual(a, component_id(*identity2, full))
        for variation in (full[1:], [dict(full[0], mode=0o600), full[1]],
                          [dict(full[0], path="lib/c"), full[1]],
                          [dict(full[0], sha256=sha(b"changed")), full[1]]):
            self.assertNotEqual(a, component_id(*identity, variation))

    def test_v1_is_strict_and_keeps_release_metadata_external(self):
        import json
        from sps_contract import validate_manifest
        op = dict(id="tool.run", mode="action", title="Test", description="Test", input={}, returns="ok")
        manifest = dict(id="demo", version="1.0.0", name="Demo", description="Test",
                        protocol={"min": 1, "max": 1}, worker="run", gui="index.html",
                        operations=[op], permissions=["compute"])
        self.assertEqual(validate_manifest(json.dumps(manifest).encode()), manifest)
        for invalid in (dict(version="1.0.0-rc.1"), dict(version="01.0.0"), dict(platform="linux-x64"),
                        dict(operations=[op, op]), dict(operations=[dict(op, mode="export")]),
                        dict(permissions=["compute", "network"]), dict(worker="run.exe"),
                        dict(protocol={"min": True, "max": 1})):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_manifest(json.dumps({**manifest, **invalid}).encode())

    def test_receipt_must_cover_real_sps_entry_and_gui(self):
        build = dict(plugin="demo", variant="sps", revision="a" * 40, target="windows-x64",
                     sha256="b" * 64, treeSha256="c" * 64, launcher={"version": "1.0.0"})
        report = dict(build, native="passed", synthetic={"ok": True}, gui="passed")
        with self.assertRaisesRegex(ValueError, "run"):
            candidates.check_report(build, report, gui=True)
        with self.assertRaisesRegex(ValueError, "GUI"):
            candidates.check_report(build, dict(report, entry="run", gui="not_tested"), gui=True)
        with self.assertRaisesRegex(ValueError, "验收"):
            candidates.check_report(build, dict(report, entry="run", sha256="d" * 64), gui=True)

    def test_bad_cache_is_not_reused(self):
        item = Asset("demo", "1", "https://example.invalid/runtime", sha(b"original"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "runtime").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                item.get(Path(tmp), False)

    def test_sps_requires_tar_execution_bit_on_all_platforms(self):
        from sps_contract import validate_inventory
        build = dict(target="windows-x64", plugin="demo", version="1.0.0",
                     archive="demo-sps-1.0.0-windows-x64.tar.gz")
        files = [dict(path=p, mode=0o644, type="file", size=20)
                 for p in ("run", "runner.py", "sps.json", "index.html", "bootstrap.py")]
        with self.assertRaisesRegex(ValueError, "run"):
            validate_inventory(build, files)
        files[0]["mode"] = 0o755
        validate_inventory(build, files)
        for extra in ("run.exe", "worker.cmd", "node.exe", "resources/CoM0.log", "resources/.sps-installed.json"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                validate_inventory(build, [*files, dict(files[0], path=extra)])


if __name__ == "__main__":
    unittest.main()
