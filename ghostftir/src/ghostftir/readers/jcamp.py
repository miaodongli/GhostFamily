"""JCAMP-DX 红外数据。实现范围见 docs/formats.md。"""

from dataclasses import dataclass, field
import io
import math
import re

import numpy as np

from ghostftir.core import AnalysisError
from .common import MAX_POINTS, check_axis, intensity_label, normalized, resolve_kind

# ASDF 首字母替代符号和首位数字；DUP 数量包含已经读到的一个值。
_SQZ = "@ABCDEFGHI"
_DIF = "%JKLMNOPQR"
_DUP = "STUVWXYZs"
_FIXED = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_AFFN = _FIXED + r"(?:[eE][+-]?\d+)?"
_SQZ_E = re.compile(f"({_FIXED})(?=[eE][0-9])", re.ASCII)
_TOKEN = re.compile(r"[A-Ra-r@%]\d*(?:\.\d+)?|[S-Zs]\d*|" + _AFFN, re.ASCII)
_SEPARATORS = re.compile(r"[\s,;]+")


def _fail(code, message):
    raise AnalysisError(code, message)


@dataclass
class _Block:
    tags: dict = field(default_factory=dict)
    layout: str = ""
    lines: list = field(default_factory=list)


def _blocks(text):
    blocks, current, link = [], None, None
    active = link_closed = False
    for raw_line in io.StringIO(text, newline=None):
        line = raw_line.split("$$", 1)[0].strip()
        if not line:
            continue
        if not line.startswith("##"):
            if active:
                current.lines.append(line)
            continue
        if link_closed:
            _fail("invalid_block", "JCAMP 复合文件结束后还有其他记录。")
        key, eq, value = line[2:].partition("=")
        key = re.sub(r"[\s_-]", "", key.upper())
        value = value.strip()
        active = False
        if key == "TITLE":
            if current is not None:
                if current.tags.get("DATATYPE", "").upper() != "LINK" or link is not None:
                    _fail("invalid_block", "JCAMP 数据块缺少结束标记。")
                link = current
            current = _Block()
        if key == "END":
            if current is not None:
                blocks.append(current)
                current = None
            elif link is None:
                _fail("invalid_block", "JCAMP 结束标记没有对应的数据块。")
            else:
                link_closed = True
            continue
        if not eq or current is None:
            _fail("invalid_block", "JCAMP 标题或标签不完整。")
        if key in {"XYDATA", "XYPOINTS", "PEAKTABLE", "DATATABLE"}:
            if current.layout:
                _fail("unsupported_encoding", "同一 JCAMP 块存在多个数据表。")
            current.layout = "peak" if key == "PEAKTABLE" else "".join(value.upper().split())
            active = True
        elif key in {"DATATYPE", "NPOINTS", "XUNITS", "YUNITS", "FIRSTX", "LASTX",
                     "XFACTOR", "YFACTOR", "DELTAX", "BLOCKS"}:
            if key in current.tags:
                _fail("invalid_block", "JCAMP 科学字段重复。")
            current.tags[key] = value
    if current is not None or not blocks or (link and not link_closed):
        _fail("invalid_block", "JCAMP 数据块未结束或为空。")
    if link and "BLOCKS" in link.tags and link.tags["BLOCKS"] != str(len(blocks)):
        _fail("invalid_block", "JCAMP 复合文件的子块数与声明不一致。")
    return blocks


def _tokens(line):
    pos = 0
    while pos < len(line):
        sep = _SEPARATORS.match(line, pos)
        if sep:
            pos = sep.end()
            if pos == len(line):
                break
        match = _TOKEN.match(line, pos)
        if not match or match.end() - pos > 64:
            _fail("unsupported_encoding", "遇到缺失值或不支持的 JCAMP 数值编码。")
        pos = match.end()
        token = match.group()
        first = token[0]
        if first in _DUP:
            yield "dup", int(str(_DUP.index(first) + 1) + token[1:])
        elif first.upper() in _SQZ + _DIF:
            alphabet = _SQZ if first.upper() in _SQZ else _DIF
            value = float(str(alphabet.index(first.upper())) + token[1:])
            yield "abs" if alphabet == _SQZ else "dif", -value if first.islower() else value
        else:
            yield "abs", float(token)


def _absolute(tokens):
    mode, value = next(tokens, (None, None))
    if mode != "abs":
        _fail("unsupported_encoding", "需要完整的坐标或强度检查值。")
    return value


def _series(block, n, xfactor):
    t = block.tags
    first, last = float(t["FIRSTX"]), float(t["LASTX"])
    if not math.isfinite(first) or not math.isfinite(last) or first == last:
        _fail("invalid_axis", "JCAMP 波数范围无效。")
    step = (last - first) / (n - 1)
    if "DELTAX" in t and not math.isclose(float(t["DELTAX"]), step, rel_tol=1e-5, abs_tol=1e-10):
        _fail("invalid_axis", "JCAMP 声明的波数步长与端点不符。")
    x = np.linspace(first, last, n)
    y = []
    check_previous = False
    for line in block.lines:
        index = len(y) - int(check_previous)
        if index >= n:
            _fail("point_count", "JCAMP 数据超过声明点数。")
        tokens = _tokens(line)
        anchor = _absolute(tokens) * xfactor
        if not math.isclose(anchor, x[index], abs_tol=abs(step) * 0.01, rel_tol=1e-9):
            # 紧排 SQZ 的 E、e 代表 ±5，可能被当作上一项的科学计数法指数。
            split = _SQZ_E.match(line)
            if not split or not math.isclose(float(split[1]) * xfactor, x[index],
                                             abs_tol=abs(step) * 0.01, rel_tol=1e-9):
                _fail("invalid_axis", "JCAMP 行首的波数校验不一致。")
            tokens = _tokens(line[split.end():])
        value = _absolute(tokens)
        if check_previous:
            if not math.isclose(y[-1], value, abs_tol=1e-10, rel_tol=1e-10):
                _fail("invalid_checkpoint", "JCAMP 差分行的强度校验不一致。")
        else:
            y.append(value)
        previous, check_previous = "abs", False
        for mode, operand in tokens:
            if mode == "dup":
                if previous == "dup":
                    _fail("unsupported_encoding", "JCAMP 重复指令连续出现。")
                if len(y) + operand - 1 > n:
                    _fail("point_count", "JCAMP 重复计数超过声明点数。")
                for _ in range(operand - 1):
                    y.append(y[-1] + value if check_previous else value)
            else:
                if len(y) >= n:
                    _fail("point_count", "JCAMP 数据超过声明点数。")
                check_previous = mode == "dif"
                value = operand
                y.append(y[-1] + value if check_previous else value)
            previous = mode
    return x, y


def _pairs(block, n, xfactor):
    x, y = [], []
    for line in block.lines:
        tokens = _tokens(line)
        for mode, value in tokens:
            if mode != "abs":
                _fail("unsupported_encoding", "JCAMP 坐标对不支持差分或重复指令。")
            x.append(value * xfactor)
            y.append(_absolute(tokens))
            if len(y) > n:
                _fail("point_count", "JCAMP 数据超过声明点数。")
    for key, position in (("FIRSTX", 0), ("LASTX", -1)):
        if y and key in block.tags and not math.isclose(float(block.tags[key]), x[position],
                                                        rel_tol=1e-7, abs_tol=1e-9):
            _fail("invalid_axis", "JCAMP 坐标对与声明的端点不符。")
    return x, y


def _decode(source, block, number, kind):
    t = block.tags
    data_type = t.get("DATATYPE", "").upper()
    if block.layout == "peak" or "PEAK TABLE" in data_type:
        _fail("peak_table_only", "仅有峰表，不能重建连续光谱。")
    if any(s in data_type for s in ("INTERFEROGRAM", "SINGLE BEAM", "BACKGROUND", "RAMAN")):
        _fail("no_spectrum", "需要成品吸光度谱或透过率谱。")
    check_axis(t["XUNITS"])
    label = t.get("YUNITS", "")
    declared = intensity_label(label)
    if declared is None and normalized(label) not in {"", "arbitrary", "unknown", "intensity"}:
        _fail("unsupported_intensity", "不支持该 JCAMP 强度单位。")
    unit = resolve_kind(declared, kind)
    n = int(t["NPOINTS"])
    xf = float(t.get("XFACTOR", 1))
    yf = float(t.get("YFACTOR", 1))
    if n < 3 or n > MAX_POINTS or not all(math.isfinite(v) and v != 0 for v in (xf, yf)):
        _fail("invalid_block", "JCAMP 点数或换算因子无效。")
    if block.layout == "(X++(Y..Y))":
        x, y = _series(block, n, xf)
    elif block.layout == "(XY..XY)":
        x, y = _pairs(block, n, xf)
    else:
        _fail("unsupported_encoding", "不支持该 JCAMP 数据表结构。")
    if len(y) != n:
        _fail("point_count", "JCAMP 解码结果与声明点数不符。")
    return source.spectrum(x, np.asarray(y) * yf, unit, name=f"{source.stem}#{number}",
                           block=number, xfactor=xf, yfactor=yf, layout=block.layout)


def read_jcamp(source, raw, kind, block):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    blocks = _blocks(text)
    if block and block > len(blocks):
        _fail("invalid_block", "JCAMP 子块编号超出范围。")
    result = []
    total = 0
    for number, item in enumerate(blocks, 1):
        if block and block != number:
            continue
        try:
            out = _decode(source, item, number, kind)
            total += len(out.x)
            if total > 2_000_000:
                _fail("input_limit", "选中的 JCAMP 总点数过多，请指定子谱。")
            result.append(out)
        except AnalysisError as exc:
            raise AnalysisError(exc.code, f"JCAMP 第 {number} 块：{exc.message}") from None
        except (KeyError, ValueError, OverflowError):
            raise AnalysisError("invalid_block", f"JCAMP 第 {number} 块缺少字段或数值格式错误。") from None
    return result
