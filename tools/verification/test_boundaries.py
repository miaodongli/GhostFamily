"""用专门构造的错误验证边界检查确实会拒绝。"""
import importlib.util
from pathlib import Path
import tempfile
import unittest


def load(script):
    spec = importlib.util.spec_from_file_location(script, Path(__file__).with_name(script + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Boundaries(unittest.TestCase):
    def test_unwanted_source(self):
        validate = load("boundaries").validate_plugin
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "ghostalpha"
            engine = base / "src/ghostalpha"
            engine.mkdir(parents=True)
            plugin = base / "sps-plugin"
            plugin.mkdir()
            (base / "pyproject.toml").write_text('[project]\nname="ghostalpha"\ndependencies=[]\n')
            (plugin / "package.json").write_text("{}")
            (plugin / "runner.py").write_text("import ghostalpha\n")
            target = engine / "compute.py"
            target.write_text("from math import sqrt\n")
            validate(base)
            for snippet in (
                "from ghostbeta import fit", "import fcntl", "import unknownlib",
                "import sys; sys.path.insert(0, 'x')", "import os; print(os.getuid())",
                "path='../ghostbeta/.venv/bin/python'",
                "from pathlib import Path; other=Path('..')/'ghostbeta'/'dist'",
                "from os import getuid as uid; print(uid())",
                "import sys as system; print(system.platform)",
                "from sys import path as modules; modules.insert(0, 'elsewhere')",
                "import os; os.environ['PYTHONPATH'] = 'elsewhere'",
                "from importlib import import_module; import_module('ghostbeta.core')",
            ):
                with self.subTest(snippet=snippet), self.assertRaises(ValueError):
                    target.write_text(snippet)
                    validate(base)
            target.write_text("import math")
            for value in ("import x from '../../ghostbeta/src/main.ts'", "import 'unlisted'",
                          "const dist = join(base, '..', 'ghostbeta', 'dist')"):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    (plugin / "build.mjs").write_text(value)
                    validate(base)

    def test_block_sensitive_objects(self):
        check = load("audit").inspect
        for path, data in (
            ("some/input.vgd", b"instrument"), ("some/file.csv", b"data"),
            ("test.env", b"key"), (".venv/script.py", b""),
            ("AGENTS.md", b""), ("ghostalpha/AGENTS.md", b""),
            ("docs/handoffs/README.md", b""), ("tools/other.c", b""),
            ("example.py", b"ghp_" + b"x" * 31),
            ("app.ts", b"/home/" + b"somebody/key"),
        ):
            with self.subTest(path=path):
                self.assertTrue(list(check(path, data)))
        self.assertEqual([], list(check("tools/launcher/v1_0_0/main.c", b"int main(void){}")))
        self.assertTrue(list(check("tools/launcher/v1_0_0/main.c", b"\0")))
