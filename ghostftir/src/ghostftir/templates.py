"""Explicit CSV/XLSX fit conditions, separate from numerical fit results."""
from __future__ import annotations

import csv
import os
from pathlib import Path
import tempfile
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from .core import AnalysisError
from .host import publish_new
from .fitting import PARAMETERS, normalize_config

_COLUMNS = ("range_min", "range_max", "max_nfev", "id", "shape",
            *PARAMETERS, "fixed",
            *(f"{p}_{side}" for p in PARAMETERS for side in ("min", "max")))


def template_rows(config: dict) -> list[dict]:
    """One peak per row, with all defaults made explicit and no observed data."""
    template = normalize_config(config)
    lo, hi = template["range"]
    rows = []
    for peak in template["peaks"]:
        row = {"range_min": lo, "range_max": hi, "max_nfev": template["max_nfev"],
               "id": peak["id"], "shape": peak["shape"], "fixed": ",".join(peak["fixed"])}
        for k in PARAMETERS:
            row[k] = peak[k]
            row[k + "_min"], row[k + "_max"] = peak["bounds"][k]
        rows.append({k: row[k] for k in _COLUMNS})
    return rows


def _file_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise AnalysisError("template_format", "拟合条件表仅支持 CSV 或 XLSX")
    return suffix


def _excel_cell(value):
    # Values that would lose bits in a spreadsheet cell stay decimal strings.
    if type(value) is float and float(format(value, ".15g")) != value:
        return repr(value)
    if type(value) is int and len(str(value)) > 15:
        return str(value)
    return value


def write_rows(stream, suffix, rows):
    """Write prevalidated rows to a CSV text stream or an XLSX binary stream."""
    if suffix == ".csv":
        writer = csv.DictWriter(stream, fieldnames=_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
        return
    from openpyxl import Workbook
    book = Workbook()
    try:
        sheet = book.active
        sheet.title = "fit"
        sheet.append(list(_COLUMNS))
        for row in rows:
            sheet.append([_excel_cell(row[key]) for key in _COLUMNS])
        book.save(stream)
    finally:
        book.close()


def write_template(path, config: dict, *, overwrite: bool = False) -> None:
    """Install a completed file atomically, never replacing a file by default."""
    path = Path(path)
    suffix = _file_type(path)
    rows = template_rows(config)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=suffix, delete=False) as file:
            tmp = Path(file.name)
        with (tmp.open("w", newline="", encoding="utf-8-sig") if suffix == ".csv"
              else tmp.open("wb")) as stream:
            write_rows(stream, suffix, rows)
        if overwrite:
            os.replace(tmp, path)
        else:
            publish_new(tmp, path)
    except FileExistsError as exc:
        raise AnalysisError("template_exists", "拟合条件表已存在，请换用新路径") from exc
    except OSError as exc:
        raise AnalysisError("template_write", "无法写入拟合条件表，请检查输出目录") from exc
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _sheet_rows(path: Path):
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    try:
        if len(book.worksheets) != 1:
            raise AnalysisError("template_sheets", "拟合条件工作簿应只包含一张表")
        rows = []
        for row in book.worksheets[0].iter_rows():
            if any(cell.data_type in {"f", "e"} for cell in row):
                raise AnalysisError("template_formula", "拟合条件表中不能含有公式或错误单元格")
            rows.append([cell.value for cell in row])
        return rows
    finally:
        book.close()


def _parse_rows(rows) -> dict:
    if not rows or len(rows[0]) != len(_COLUMNS) or set(rows[0]) != set(_COLUMNS):
        raise AnalysisError("template_header", "请使用标准拟合条件表头")
    peaks = []
    shared = None
    for values in rows[1:]:
        if all(value is None or value == "" for value in values):
            continue
        if len(values) != len(_COLUMNS) or any(isinstance(v, bool) for v in values):
            raise AnalysisError("template_row", "拟合条件表中有无效行")
        row = dict(zip(rows[0], values))
        settings = ([float(row["range_min"]), float(row["range_max"])], int(str(row["max_nfev"])))
        if shared is not None and settings != shared:
            raise AnalysisError("template_inconsistent", "各行的区间和迭代上限必须相同")
        shared = settings
        fixed = row["fixed"]
        if not isinstance(fixed, (str, type(None))):
            raise AnalysisError("template_fixed", "固定参数应填写用逗号分隔的参数名")
        peak = {"id": row["id"], "shape": row["shape"], "bounds": {},
                "fixed": [s.strip() for s in fixed.split(",")] if fixed else []}
        for key in PARAMETERS:
            peak[key] = float(row[key])
            bounds = (row[key + "_min"], row[key + "_max"])
            peak["bounds"][key] = [None if v in (None, "") else float(v) for v in bounds]
        peaks.append(peak)
    if shared is None:
        raise AnalysisError("template_empty", "拟合条件表中没有组分")
    return normalize_config({"range": shared[0], "max_nfev": shared[1], "peaks": peaks})


def read_template(path) -> dict:
    """Read a previously authorized fit conditions file, never evaluate formulas."""
    path = Path(path)
    suffix = _file_type(path)
    try:
        if suffix == ".csv":
            with path.open(newline="", encoding="utf-8-sig") as src:
                rows = list(csv.reader(src, strict=True))
        else:
            rows = _sheet_rows(path)
        return _parse_rows(rows)
    except AnalysisError:
        raise
    except (OSError, ValueError, TypeError, KeyError, csv.Error, BadZipFile, ParseError) as exc:
        raise AnalysisError("template_read", "无法读取拟合条件表，请检查文件格式和参数") from exc
