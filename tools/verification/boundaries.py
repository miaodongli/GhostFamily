"""稀疏检出一个插件时独立执行的源码边界检查。"""
from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import sys
import tomllib

ADAPTERS = {"host.py", "_windows.py", "_posix.py", "cli.py"}
NATIVE = {"fcntl", "msvcrt", "_winapi", "winreg", "pwd", "grp", "termios", "resource"}
PLATFORM = {
    "os.getuid", "os.geteuid", "os.fork", "os.uname", "os.name", "sys.platform",
    "signal.setitimer", "signal.SIGALRM", "ctypes.WinDLL", "os.chown", "platform.system",
    "platform.machine", "os.link",
}
MODULES = re.compile(r"""(?:\bfrom\s+|^\s*import\s+|\b(?:import|require)\(\s*)['"]([^'"\s]+)['"]""", re.M)
FOREIGN = re.compile(r"(?i)(?:^|[\\/])(ghost[a-z0-9_-]+)[\\/](?:\.venv[^\\/]*|\.python|src|dist|sps-plugin|release)\b")


def python_imports(node):
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if isinstance(node, ast.ImportFrom) and not node.level:
        return [node.module]
    if (isinstance(node, ast.Call) and ast.unparse(node.func) in
            {"__import__", "import_module", "importlib.import_module"}
            and node.args and isinstance(node.args[0], ast.Constant)):
        return [node.args[0].value]
    return []


def validate_plugin(path):
    base = path.resolve(strict=True)
    manifest = tomllib.loads((base / "pyproject.toml").read_text(encoding="utf-8"))
    name = manifest["project"]["name"]
    if base.name != name:
        raise ValueError("插件目录与项目名不一致")
    own = base / "src" / name
    page = base / "sps-plugin"
    js = json.loads((page / "package.json").read_bytes())
    py_modules = {re.split(r"[\[<>=!~ ;]", dep)[0].replace("-", "_")
                  for dep in manifest["project"]["dependencies"]}
    js_modules = set(js.get("dependencies", {})) | set(js.get("devDependencies", {}))
    sources = [*own.rglob("*.py"), page / "runner.py",
               *page.glob("*.mjs"), *page.joinpath("src").rglob("*")]
    problems = []
    for source in sources:
        if source.is_symlink() or not source.resolve().is_relative_to(base):
            problems.append(f"链接或外部源文件 {source.name}")
            continue
        if not source.is_file() or source.suffix not in {".py", ".mjs", ".ts", ".tsx", ".js"}:
            continue
        relative = source.relative_to(base)
        code = source.read_text(encoding="utf-8")

        def issue(reason):
            problems.append(f"{relative} {reason}")

        def check_string(value):
            if value == "PYTHONPATH":
                issue("不可覆盖导入路径")
            for plugin in FOREIGN.findall(value):
                if plugin.lower() != name:
                    issue(f"引用相邻插件 {plugin}")
            if re.search(r"(?i)(?:/mnt/[a-z]/|/home/|/Users/|[a-z]:\\+Users\\+)", value):
                if not value.startswith(("https://", "http://")):
                    issue("代码依赖个人目录")

        # 同时识别拼接路径中的独立目录名，避免漏掉 join(base, '..', 'ghostbeta', 'dist')。
        for literal in re.findall(r"""['"`](ghost[a-z0-9_]+)['"`]""", code, re.I):
            if literal.lower() != name:
                issue(f"引用其他插件目录 {literal}")
        if source.suffix != ".py":
            check_string(code)
            for spec in MODULES.findall(code):
                if spec.startswith("node:"):
                    continue
                if spec.startswith("."):
                    if not (source.parent / spec).resolve().is_relative_to(base):
                        issue("前端导入越出插件")
                    continue
                if not any(spec == m or spec.startswith(m + "/") for m in js_modules):
                    issue(f"未声明的前端包 {spec}")
            continue
        tree = ast.parse(code, str(relative))
        aliases = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                aliases.update({a.asname: a.name for a in node.names if a.asname})
            if isinstance(node, ast.ImportFrom) and not node.level:
                for a in node.names:
                    attr = f"{node.module}.{a.name}"
                    if attr == "sys.path" or (source.name not in ADAPTERS and attr in PLATFORM):
                        issue(f"行 {node.lineno} 平台或导入路径调用 {attr}")
                    aliases[a.asname or a.name] = attr
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                check_string(node.value)
            if isinstance(node, ast.Attribute):
                head, sep, tail = ast.unparse(node).partition(".")
                attr = aliases.get(head, head) + sep + tail
                if attr == "sys.path" or (source.name not in ADAPTERS and attr in PLATFORM):
                    issue(f"行 {node.lineno} 平台或导入路径调用 {attr}")
            for module in python_imports(node):
                key = module.split(".")[0]
                if key in NATIVE and source.name not in ADAPTERS:
                    issue(f"行 {node.lineno} 平台包 {key}")
                if key.startswith("ghost") and key != name:
                    issue(f"行 {node.lineno} 跨插件导入 {key}")
                if key and key not in sys.stdlib_module_names | py_modules | {name}:
                    issue(f"行 {node.lineno} 未声明的 Python 包 {key}")
    if problems:
        raise ValueError("\n".join(problems))
    print(f"{name} source boundaries checked")


if __name__ == "__main__":
    validate_plugin(Path(sys.argv[1]))
