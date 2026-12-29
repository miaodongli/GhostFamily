"""从已授权的文件中选谱。保留坐标和强度之间的逐行对应关系。"""

from contextlib import closing
import csv
import io
import math
import re
import warnings
from zipfile import ZipFile

from ghostftir.core import AnalysisError
from .common import MAX_POINTS, intensity_label, normalized, resolve_kind

MAX_COLUMNS = 256
MAX_CELLS = 2_000_000


def _blank(cell):
    return cell is None or (isinstance(cell, str) and not cell.strip())


def _index(name):
    if not re.fullmatch(r"[A-Za-z]{1,3}", name):
        raise AnalysisError("invalid_selection", "列选择请使用 A:C 或 A,C。")
    value = 0
    for c in name.upper():
        value = value * 26 + ord(c) - 64
    return value - 1


def _column_name(index):
    name = ""
    while index >= 0:
        name = chr(65 + index % 26) + name
        index = index // 26 - 1
    return name


def _select_columns(columns, width):
    if columns is None:
        return list(range(width))
    if not isinstance(columns, str):
        raise AnalysisError("invalid_selection", "请指定需要的列。")
    indices = []
    for group in columns.split(","):
        parts = [_index(item.strip()) for item in group.split(":")]
        if len(parts) > 2 or parts[0] > parts[-1] or parts[-1] >= width:
            raise AnalysisError("invalid_selection", "所选列超出数据范围或区间顺序不正确。")
        indices.extend(range(parts[0], parts[-1] + 1))
    if len(set(indices)) != len(indices):
        raise AnalysisError("invalid_selection", "所选列不能重复。")
    return indices


def _cell(row, column):
    return row[column] if column < len(row) else None


def _read_text(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AnalysisError("invalid_encoding", "请提供 UTF-8 文本。") from None
    delimiter = None
    started = False
    for line_no, line in enumerate(io.StringIO(text, newline=None), 1):
        if not line.strip():
            yield line_no, []
            continue
        if line.lstrip().startswith(("#", "//")):
            continue
        if line.lstrip().startswith(";") and delimiter != ";":
            continue
        found = [d for d in (",", "\t", ";") if d in line]
        if not started:
            started = True
            delimiter = found[0] if found else None
        if len(found) > 1 or (found and found[0] != delimiter):
            raise AnalysisError("ambiguous_columns", f"第 {line_no} 行的分隔符不一致。")
        try:
            row = next(csv.reader([line], delimiter=delimiter, strict=True)) if delimiter else line.split()
        except csv.Error:
            raise AnalysisError("invalid_row", f"请核对第 {line_no} 行的引号及字段。") from None
        yield line_no, row


def _sheets(names, selected):
    if selected is None:
        return names
    if isinstance(selected, str):
        selected = [selected]
    if (not isinstance(selected, (list, tuple)) or not selected
            or not all(isinstance(item, str) for item in selected) or len(set(selected)) != len(selected)
            or any(name not in names for name in selected)):
        raise AnalysisError("invalid_selection", "请核对工作表名称，不能重复选择。")
    return selected


class _PercentDisplay(float):
    """Excel 保存原值，显示时由格式乘以 100。"""


def _styled_value(value, fmt):
    if (type(value) in (int, float) and fmt and "%" in fmt
            and "%" in re.sub(r'"[^"]*"|\\.', "", fmt)):
        return _PercentDisplay(value)
    return value


def _legacy_value(book, cell):
    if cell.ctype != 2:
        return cell.value if cell.ctype in (0, 1, 6) else False
    style = book.xf_list[cell.xf_index]
    fmt = book.format_map.get(style.format_key)
    return _styled_value(cell.value, fmt.format_str if fmt else None)


def _excel(raw, suffix, sheets):
    if suffix == "xlsx":
        import openpyxl
        with ZipFile(io.BytesIO(raw)) as archive:
            if (len(archive.infolist()) > 4096
                    or sum(f.file_size for f in archive.infolist()) > 256 * 1024**2):
                raise AnalysisError("input_limit", "工作簿展开规模超过限制。")
        book = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, keep_links=False)
        try:
            for name in _sheets(book.sheetnames, sheets):
                ws = book[name]
                if (ws.max_row or 0) > MAX_POINTS + 1 or (ws.max_column or 0) > MAX_COLUMNS:
                    raise AnalysisError("input_limit", "工作表尺寸超出限制。")
                ws.reset_dimensions()
                yield name, enumerate(([_styled_value(c.value, c.number_format) for c in row]
                                       for row in ws.iter_rows()), 1)
        finally:
            book.close()
    else:
        import xlrd
        book = xlrd.open_workbook(file_contents=raw, on_demand=True, ragged_rows=True,
                                  formatting_info=True, logfile=io.StringIO())
        try:
            for name in _sheets(book.sheet_names(), sheets):
                ws = book.sheet_by_name(name)
                yield name, ((i + 1, [_legacy_value(book, cell) for cell in ws.row(i)])
                             for i in range(ws.nrows))
        finally:
            book.release_resources()


def _axis(value):
    label = normalized(value)
    if label in {"cm-1", "1/cm", "/cm"}:
        return True
    return bool(re.fullmatch(r"(?:x|波数|wn|wavenumbers?)\d*(?:/?cm-1|1/cm|/cm)?", label))


def _number(value, line, col):
    if not isinstance(value, bool):
        try:
            n = float(value)
            if math.isfinite(n):
                return n
        except (ValueError, TypeError, OverflowError):
            pass
    raise AnalysisError("invalid_row", f"第 {line} 行 {_column_name(col)} 列缺失或不是有限数值。")


def _parse(source, sheet, lines, kind, layout, columns, rows):
    content = []
    width = cells = 0
    for line, row in lines:
        width = max(width, len(row))
        cells += len(row)
        if width > MAX_COLUMNS or cells > MAX_CELLS or len(content) > MAX_POINTS:
            raise AnalysisError("input_limit", "光谱表格超出行列或单元格数量限制。")
        if any(not _blank(value) for value in row):
            content.append((line, row))
        elif content:
            content.append((line, []))
    while content and not content[-1][1]:
        content.pop()
    if not content:
        raise AnalysisError("empty_input", "未找到光谱数据。")
    cols = _select_columns(columns, width)
    if columns is None:
        cols = [i for i in cols if any(not _blank(_cell(row, i)) for _, row in content)]
    header = content[0][1]
    # 只用列标签识别物理含义。无表头时要求用户明确类型及多谱布局。
    try:
        float(_cell(header, cols[0]))
        has_header = False
    except (ValueError, TypeError):
        has_header = True
    if has_header:
        content.pop(0)
        if normalized(_cell(header, cols[0])) in {"index", "idx", "point", "row", "序号"}:
            cols.pop(0)
    if len(cols) < 2:
        raise AnalysisError("ambiguous_columns", "需要一列波数和至少一列强度。")
    if rows is not None:
        if not isinstance(rows, str) or not re.fullmatch(r"[1-9]\d{0,8}:[1-9]\d{0,8}", rows):
            raise AnalysisError("invalid_selection", "行范围须为起始行:终止行。")
        begin, end = map(int, rows.split(":"))
        if not content or begin > end or end > content[-1][0]:
            raise AnalysisError("invalid_selection", "行范围超出数据范围。")
        content = [(line, row) for line, row in content if begin <= line <= end]
    if not content:
        raise AnalysisError("empty_input", "所选范围没有光谱点。")
    axes = [i for i, c in enumerate(cols) if has_header and _axis(_cell(header, c))]
    if has_header and (not axes or axes[0] != 0):
        raise AnalysisError("unsupported_axis", "首列需要 cm⁻¹ 波数标记。")
    if layout == "auto":
        if not has_header and len(cols) > 2:
            raise AnalysisError("ambiguous_columns", "无表头时请指定共用波数列或成对列。")
        layout = "pairs" if len(axes) > 1 else "shared"
    expected_axes = list(range(0, len(cols), 2)) if layout == "pairs" else [0]
    if ((has_header and expected_axes != axes) or (layout == "pairs" and len(cols) % 2)):
        raise AnalysisError("ambiguous_columns", "列标签与指定的波数、强度列关系不符。")
    pairs = list(zip(cols[::2], cols[1::2])) if layout == "pairs" else [(cols[0], c) for c in cols[1:]]
    spectra = []
    for xcol, ycol in pairs:
        label = _cell(header, ycol) if has_header else None
        if normalized(label) in {"reflectance", "%r", "r%", "反射率", "interferogram", "singlebeam"}:
            raise AnalysisError("unsupported_intensity", "需要成品吸光度或透过率谱。")
        unit = resolve_kind(intensity_label(label), kind)
        x, y = [], []
        ended = None
        runs = []
        for line, row in content:
            a, b = _cell(row, xcol), _cell(row, ycol)
            if _blank(a) and _blank(b):
                ended = ended or line
                continue
            if ended:
                raise AnalysisError("invalid_row", f"第 {ended} 行缺失光谱点。")
            if isinstance(a, _PercentDisplay) or (
                    isinstance(b, _PercentDisplay) and unit != "transmittance"):
                raise AnalysisError("unit_conflict", "百分比显示与所选单位不符，请核对底层数值和表头。")
            if runs and runs[-1][1] == line - 1:
                runs[-1][1] = line
            else:
                runs.append([line, line])
            x.append(_number(a, line, xcol))
            y.append(_number(b, line, ycol))
        if len(x) < 3:
            raise AnalysisError("insufficient_points", "每条光谱至少需要三个采样点。")
        names = [_column_name(xcol), _column_name(ycol)]
        name = source.stem + (f"/{sheet}" if sheet else "")
        if len(pairs) > 1:
            name += f"/{names[1]}"
        spectra.append(source.spectrum(x, y, unit, name=name, sheet=sheet, columns=names,
                                       rows=[runs[0][0], runs[-1][1]], layout=layout,
                                       label=str(label) if label is not None else None,
                                       **({"row_runs": runs} if len(runs) > 1 else {})))
    return spectra


def read_table(source, raw, kind, layout, sheets, columns, rows):
    if not isinstance(layout, str) or layout not in {"auto", "shared", "pairs"}:
        raise AnalysisError("invalid_layout", "表格布局请选择 auto、shared 或 pairs。")
    if source.format in {"txt", "csv"}:
        if sheets is not None:
            raise AnalysisError("invalid_selection", "文本文件没有工作表。")
        return _parse(source, None, _read_text(raw), kind, layout, columns, rows)
    result = []
    try:
        # 例如 openpyxl 遇到越界日期会在警告中直接打印原单元格值。
        with warnings.catch_warnings(record=True) as notices, closing(
                _excel(raw, source.format, sheets)) as workbook:
            for sheet, lines in workbook:
                result.extend(_parse(source, sheet, lines, kind, layout, columns, rows))
    except AnalysisError:
        raise
    except ImportError:
        raise AnalysisError("reader_unavailable", "未安装此 Excel 格式的读取器。") from None
    except Exception:
        raise AnalysisError("invalid_workbook", "无法解析工作簿，请检查格式、损坏或加密。") from None
    if notices:
        warnings.warn("工作簿包含读取器无法完整解析的格式，请核对原表。", stacklevel=2)
    if not result:
        raise AnalysisError("empty_input", "工作簿中没有可用光谱。")
    return result
