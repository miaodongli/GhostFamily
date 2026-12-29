"""从项目的独立锁选取目标 wheel。下载和离线组装分离。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib
from urllib.parse import unquote, urlsplit

from packaging.requirements import Requirement
from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import canonicalize_name, parse_wheel_filename


HOSTS = {
    "linux-x64": ("linux", "x86_64", "GNU/Linux x86-64, glibc >= 2.28, libstdc++, libgcc, zlib"),
    "windows-x64": ("win32", "AMD64", "Windows x64, UCRT, VC++ 14 runtime"),
    "macos-arm64": ("darwin", "arm64", "macOS 14+ Apple Silicon, Accelerate"),
}


def load(path):
    with path.open("rb") as stream:
        return tomllib.load(stream)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass(frozen=True)
class Asset:
    name: str
    version: str
    url: str
    sha256: str

    @property
    def filename(self):
        return unquote(urlsplit(self.url).path.rsplit("/", 1)[1])

    def record(self):
        return {**asdict(self), "filename": self.filename}

    def get(self, cache, fetch):
        file = self.filename
        if not re.fullmatch(r"[A-Za-z0-9_.+-]+", file) or file in {".", ".."}:
            raise ValueError("无效的组件文件名")
        dest = cache / file
        if dest.is_symlink():
            raise ValueError(f"拒绝输入链接 {file}")
        if dest.exists():
            if not dest.is_file() or digest(dest) != self.sha256:
                raise ValueError(f"构建输入摘要错误 {file}")
            return dest
        if not fetch:
            raise FileNotFoundError(f"缺少已锁定的本地输入 {file}，请先执行 fetch")
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            partial = Path(tmp) / file
            print("fetch", file, flush=True)
            subprocess.run(["curl", "-qfsSL", "--connect-timeout", "20", "--retry", "3",
                            "--max-time", "900", "--proto", "=https", "--proto-redir", "=https",
                            self.url, "-o", partial], check=True)
            if digest(partial) != self.sha256:
                raise ValueError(f"下载摘要错误 {file}")
            partial.replace(dest)
        return dest


def python_asset(recipe, target):
    version = recipe["python"]
    build = load(Path(__file__).with_name("runtimes.toml"))["python"][version]
    if build["abi"] != "cp311":
        raise ValueError("该版本构建器仅验证了 CPython 3.11")
    item = build[target]
    filename = f'cpython-{version}-{item["triple"]}-install_only_stripped.tar.gz'
    url = "https://github.com/astral-sh/python-build-standalone/releases/download/"
    return Asset("cpython", version, url + version.split("+")[1] + "/" + filename, item["sha256"]), item["executable"]


def node_asset(version, target):
    node = load(Path(__file__).with_name("runtimes.toml"))["node"][version][target]
    url = f'https://nodejs.org/dist/v{version}/{node["file"]}'
    return Asset("node", version, url, node["sha256"])


def wheel_ranks(target):
    if target == "linux-x64":
        platforms = [f"manylinux_2_{minor}_x86_64" for minor in range(28, 16, -1)]
        platforms += ["manylinux2014_x86_64", "manylinux2010_x86_64", "manylinux1_x86_64"]
    elif target == "windows-x64":
        platforms = ["win_amd64"]
    elif target == "macos-arm64":
        platforms = list(mac_platforms((14, 0), "arm64"))
    else:
        raise ValueError(target)
    tags = list(cpython_tags((3, 11), ["cp311"], platforms))
    tags += list(compatible_tags((3, 11), "cp311", platforms))
    return {tag: i for i, tag in reversed(list(enumerate(tags)))}


def production(project, target):
    # 锁定的导出结果只用于选取依赖闭包，下载地址和 SHA-256 均从 uv.lock 读取。
    out = subprocess.check_output([
        "uv", "export", "--offline", "--locked", "--no-default-groups",
        "--no-emit-project", "--no-hashes", "--no-header", "--no-annotate",
    ], cwd=project, text=True, encoding="utf-8")
    os_name, machine, _ = HOSTS[target]
    markers = {
        "sys_platform": os_name, "os_name": "nt" if os_name == "win32" else "posix",
        "platform_system": {"linux": "Linux", "darwin": "Darwin", "win32": "Windows"}[os_name],
        "platform_machine": machine, "python_version": "3.11",
        "python_full_version": (project / ".python-version").read_text().strip(),
        "implementation_name": "cpython", "platform_python_implementation": "CPython",
    }
    for line in out.splitlines():
        req = Requirement(line)
        if req.marker and not req.marker.evaluate(markers):
            continue
        if not re.fullmatch(r"==[\w.+-]+", str(req.specifier)) or req.url:
            raise ValueError(f"生产依赖未精确锁定 {req.name}")
        yield canonicalize_name(req.name), str(req.specifier)[2:]


def wheels(project, target):
    lock = load(project / "uv.lock")
    ranks = wheel_ranks(target)
    for name, version in production(project, target):
        matches = [p for p in lock["package"] if p["name"] == name and p["version"] == version]
        if len(matches) != 1 or matches[0]["source"] != {"registry": "https://pypi.org/simple"}:
            raise ValueError(f"无法确定可信的锁定来源 {name}")
        choices = []
        for row in matches[0].get("wheels", []):
            if not row["url"].startswith("https://files.pythonhosted.org/packages/"):
                raise ValueError(f"未批准的下载源 {name}")
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", row["hash"]):
                raise ValueError(f"无效摘要 {name}")
            item = Asset(name, version, row["url"], row["hash"][7:])
            n, v, _, tags = parse_wheel_filename(item.filename)
            if (n, str(v)) != (name, version):
                raise ValueError("wheel 身份与版本不符")
            for tag in tags:
                if tag in ranks:
                    choices.append((ranks[tag], item.filename, item))
        if not choices:
            raise ValueError(f"{name} {version} 缺少可用的 {target} wheel")
        yield min(choices, key=lambda entry: entry[:2])[2]


def select(project, recipe, target, gui):
    python, executable = python_asset(recipe, target)
    assets = [python, *wheels(project, target)]
    if gui:
        assets.append(node_asset(recipe["gui"]["node"], target))
    return assets, executable


def obtain(assets, cache, fetch):
    with ThreadPoolExecutor(max_workers=5) as pool:
        return dict(zip(assets, pool.map(lambda a: a.get(cache, fetch), assets), strict=True))
