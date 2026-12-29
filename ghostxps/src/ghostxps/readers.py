"""Only instrument data and structured XPS exchange formats are accepted."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from .model import Spectrum, XPSError


def read(path) -> list[Spectrum]:
    p = Path(path).expanduser()
    ext = p.suffix.lower()
    if ext in (".vgd", ".vgp"):
        from .avantage import read_vgd, read_vgp

        parse = read_vgd if ext == ".vgd" else read_vgp
    elif ext in (".vms", ".npl"):
        from .vamas import read_vamas

        parse = read_vamas
    else:
        raise XPSError("unsupported_format", "只接受 VGD、VGP、VAMAS (.vms/.npl) 专用光谱")
    if not p.is_file():
        raise XPSError("missing_input", "未找到指定文件")
    try:
        spectra = parse(p)
    except XPSError:
        raise
    except Exception as e:
        raise XPSError("invalid_input", f"{ext} 数据结构损坏或版本不受支持") from e
    if not spectra:
        raise XPSError("empty_input", "没有受支持的 XPS 谱")
    out = []
    with p.open("rb") as f:
        import hashlib

        fingerprint = hashlib.file_digest(f, "sha256").hexdigest()
    for i, s in enumerate(spectra, 1):
        h = sha256(f"{fingerprint}|{i}|{s.energy}|{s.unit}".encode())
        h.update(s.x.astype("<f8", copy=False).tobytes())
        h.update(s.y.astype("<f8", copy=False).tobytes())
        out.append(
            replace(
                s,
                id=h.hexdigest()[:20],
                meta={**s.meta, "file_sha256": fingerprint, "ordinal": i, "container": ext[1:]},
            )
        )
    return out
