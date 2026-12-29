"""只处理调用方已授权的本地文件。选择工作表、列或行不等于访问隔离。"""

from hashlib import sha256
from pathlib import Path
from stat import S_ISREG

from ghostftir.core import AnalysisError, Spectrum
from .common import Source

MAX_BYTES = 20_000_000
TABLES = {".csv", ".txt", ".xls", ".xlsx"}
JCAMP = {".jdx", ".dx", ".jcamp"}
KINDS = {"absorbance", "percent", "transmittance", "unknown"}


def read_spectra(path, *, kind=None, layout="auto", sheets=None, columns=None,
                 rows=None, block=None, restricted=False) -> list[Spectrum]:
    """已授权整份文件时调用。restricted=True 表示仅授权文件片段，当前拒绝打开。"""
    if restricted is not False:
        raise AnalysisError("scope_unsupported", "仅获准读取片段，请提供限定范围的文件。")
    if kind is not None and (not isinstance(kind, str) or kind not in KINDS):
        raise AnalysisError("invalid_intensity_kind", "请确认纵轴的强度类型。")
    if block is not None and (type(block) is not int or block < 1):
        raise AnalysisError("invalid_block", "成品谱编号从 1 开始。")
    path = Path(path)
    suffix = path.suffix.lower()
    # OPUS 常用数字扩展名。读取器还会核对内部签名与目录。
    if suffix[1:].isascii() and suffix[1:].isdigit():
        suffix = ".opus"
    if suffix not in TABLES | JCAMP | {".spa", ".spc", ".opus"}:
        raise AnalysisError("unsupported_format", "不支持该文件格式。")
    if suffix not in TABLES and (
        layout != "auto" or any(item is not None for item in (sheets, columns, rows))
    ):
        raise AnalysisError("invalid_selection", "表格选项只适用于表格。")
    if suffix in TABLES and block is not None:
        raise AnalysisError("invalid_selection", "请选择工作表和列，表格没有成品谱编号。")
    try:
        if not S_ISREG(path.stat().st_mode):
            raise AnalysisError("invalid_source", "请选择普通本机文件。")
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if not raw:
            raise AnalysisError("empty_input", "输入文件为空。")
        if len(raw) > MAX_BYTES:
            raise AnalysisError("input_limit", "单个光谱文件不能超过 20 MB。")
        source = Source(path.stem, suffix[1:], sha256(raw).hexdigest(),
                        sha256(bytes(path.resolve())).hexdigest())
    except OSError:
        raise AnalysisError("source_unavailable", "输入文件不可用，请核对本机授权与文件位置。") from None
    if suffix in TABLES:
        from .tables import read_table
        return read_table(source, raw, kind, layout, sheets, columns, rows)
    if suffix in JCAMP:
        from .jcamp import read_jcamp
        return read_jcamp(source, raw, kind, block)
    from .native import read_native
    return read_native(source, raw, kind, block)
