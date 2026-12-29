import tempfile
import unittest
from pathlib import Path

from v1_0_0.build import component_id
from v1_0_0.inputs import Asset, digest, sha
from v1_0_0.tree import Tree, check_archive, tree_id


class Packages(unittest.TestCase):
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

    def test_bad_cache_is_not_reused(self):
        item = Asset("demo", "1", "https://example.invalid/runtime", sha(b"original"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "runtime").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                item.get(Path(tmp), False)


if __name__ == "__main__":
    unittest.main()
