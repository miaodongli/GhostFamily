import tempfile
import unittest
from pathlib import Path

from v1_0_0.inputs import Asset, digest, sha
from v1_0_0.tree import Tree, check_archive, tree_id


class Packages(unittest.TestCase):
    def test_paths(self):
        for name in ("../input", "/tmp/data", "drive:a", "a\\b", "a//b", "test/data",
                     "site/a.VGD", "foo.png.vms", ".env", "site/user.pth", "NUL.txt",
                     "one/.venv/input", "one/.sps-installed.json", "one/tool.whl"):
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

    def test_bad_cache_is_not_reused(self):
        item = Asset("demo", "1", "https://example.invalid/runtime", sha(b"original"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "runtime").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                item.get(Path(tmp), False)


if __name__ == "__main__":
    unittest.main()
