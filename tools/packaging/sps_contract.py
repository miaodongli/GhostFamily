"""SPS v1 插件侧契约。固定协议快照，不加载或启动宿主。"""
import json
import re
from html.parser import HTMLParser

from v1_0_0.tree import check, safe

BASELINE = "a338e87678354be8b083b9045bb1c75371b47fd2"
IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,63}")


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "JSON 字段重复")
    return obj


def short(text, size):
    return (isinstance(text, str) and text.strip() and len(text) <= size
            and not re.search(r"[\x00-\x1f\x7f-\x9f]", text))


def validate_manifest(raw):
    check(len(raw) <= 512 << 10, "清单过大")
    m = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    fields = {"id", "name", "description", "version", "protocol", "gui", "worker",
              "operations", "permissions"}
    check(isinstance(m, dict) and fields <= m.keys() <= fields | {"author"}, "v1 清单字段错误")
    check(isinstance(m["id"], str) and IDENTIFIER.fullmatch(m["id"])
          and short(m["name"], 80) and short(m["description"], 320)
          and isinstance(m.get("author", ""), str) and len(m.get("author", "")) <= 80, "插件身份无效")
    check(isinstance(m["version"], str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", m["version"])
          and all(len(p) <= 10 and str(int(p)) == p and int(p) < 2**32 for p in m["version"].split(".")),
          "版本必须为三段十进制整数")
    protocol = m["protocol"]
    check(isinstance(protocol, dict) and protocol.keys() == {"min", "max"}
          and all(type(v) is int and 1 <= v < 2**32 for v in protocol.values())
          and protocol["min"] == 1 and m["gui"] == "index.html" and m["worker"] == "run", "非 v1 入口")
    permissions = m["permissions"]
    check(isinstance(permissions, list) and all(p in ("compute", "input", "output") for p in permissions)
          and "compute" in permissions and len(set(permissions)) == len(permissions), "权限无效")
    ops = m["operations"]
    check(isinstance(ops, list) and 0 < len(ops) <= 256, "操作数量无效")
    seen = set()
    for op in ops:
        check(isinstance(op, dict) and op.keys() == {"id", "title", "description", "mode", "input", "returns"}
              and short(op["id"], 96) and all(IDENTIFIER.fullmatch(i) for i in op["id"].split("."))
              and op["id"] not in seen and short(op["title"], 100) and short(op["description"], 800)
              and short(op["returns"], 500) and isinstance(op["input"], dict), "操作声明无效")
        seen.add(op["id"])
        check(op["mode"] in ("action", "read") or (op["mode"] == "open" and "input" in permissions)
              or (op["mode"] in ("save", "export") and "output" in permissions), "操作与权限不符")
    return m


class InlinePage(HTMLParser):
    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ("src", "srcset", "poster") or (tag == "link" and key == "href"):
                check(value and value.startswith("data:"), "SPS 界面不能依赖外部资源")


def validate_page(page, sdk):
    check(0 < len(page) <= 32 << 20 and sdk and sdk in page, "内联 SDK 缺失或页面超限")
    parser = InlinePage()
    parser.feed(page.decode("utf-8"))
    parser.close()


def validate_inventory(build, files):
    expected = f"{build['plugin']}-sps-{build['version']}-{build['target']}.tar.gz"
    check(build["archive"] == expected, "SPS 归档名称与平台不符")
    top = {"run", "runner.py", "bootstrap.py", "python", "sps.json", "index.html",
           "LICENSE", "THIRD_PARTY.md", "licenses", "resources", "icon.png"}
    seen = set()
    for row in files:
        name = row["path"]
        parts = safe(name).parts
        check(parts[0] in top and name.casefold() not in seen and not any(
            re.fullmatch(r"(?i)(?:com|lpt)[0-9](?:\..*)?|(?:conin|conout)\$(?:\..*)?|\.sps-installed\.json",
                         part) for part in parts), "不兼容的 SPS 路径")
        seen.add(name.casefold())
    entries = {r["path"]: r for r in files if r["type"] == "file"}
    check({"run", "runner.py", "bootstrap.py", "sps.json", "index.html"} <= entries.keys()
          and entries["run"]["mode"] & 0o111, "缺少根入口或 run 可执行位")
    check(not {"python/python.exe", "python/bin/python3.11"} & seen, "SPS 不带第二个 Python 入口")
    check(entries["sps.json"]["size"] <= 512 << 10 and 0 < entries["index.html"]["size"] <= 32 << 20,
          "SPS 清单或界面大小无效")


def validate_entry(target, data):
    if target == "linux-x64":
        valid = (len(data) >= 64 and data[:7] == b"\x7fELF\x02\x01\x01"
                 and data[16:18] in (b"\x02\0", b"\x03\0") and data[18:20] == b"\x3e\0")
    elif target == "windows-x64":
        pe = int.from_bytes(data[60:64], "little")
        valid = (data[:2] == b"MZ" and 64 <= pe <= len(data) - 64
                 and data[pe:pe + 6] == b"PE\0\0\x64\x86" and not data[pe + 23] & 0x20
                 and data[pe + 24:pe + 26] == b"\x0b\x02")
    else:
        valid = (target == "macos-arm64" and len(data) >= 32
                 and data[:8] == b"\xcf\xfa\xed\xfe\x0c\0\0\x01"
                 and data[12:16] == b"\x02\0\0\0")
    check(valid, f"run 不是 {target} 原生可执行程序")
