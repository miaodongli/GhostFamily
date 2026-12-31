"""Explicit, single-purpose exports. No workbook side sheets or automatic backups."""
from __future__ import annotations

import csv
from contextlib import contextmanager
from io import BytesIO, StringIO
import json
from .host import publish_new
from pathlib import Path
import tempfile

import numpy as np

from .application import stage
from .core import AnalysisError
from .preview import choose, render, _single


TABLES = ("raw", "curves", "baseline", "difference", "peaks", "candidates",
          "bands", "comparisons", "fit", "areas", "components", "template", "qc",
          "baseline_qc", "measurement_peaks")


@contextmanager
def fresh_file(path):
    """Publish after close, atomically, without replacing another file."""
    path = Path(path)
    if path.exists() or path.is_symlink():
        raise AnalysisError("output_exists", "目标已经存在，请另选新文件名")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".ghostftir-",
                                     suffix=path.suffix, delete=False) as f:
        tmp = Path(f.name)
    try:
        yield tmp
        publish_new(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _origin(s):
    return {k: s.meta[k] for k in ("source_sha256", "sheet", "columns", "rows", "block",
                                   "parent", "original_direction", "resolution_cm1")
            if k in s.meta}


def _curve(s, fields):
    for x, y in zip(s.x, s.y):
        yield {"wavenumber_cm-1": x, "intensity": y, "unit": s.kind, **fields}


def records(out, table, *, samples=None, step=None):
    rows = choose(out, samples)
    tag = {"version": out.get("version", 1), "engine": out["engine"]}
    if table in ("comparisons", "difference"):
        pairs = out["comparisons"] if table == "comparisons" else out["differences"]
        for item in pairs:
            meta = item if table == "comparisons" else item.meta
            b, a = meta["target"], meta["reference"]
            if b not in rows or a not in rows:
                continue
            key = "detected" if table == "comparisons" and meta["source"] == "peaks" else "spectrum"
            target = rows[b][key]
            ref = rows[a][key]
            fields = {**tag, **meta, "target_origin": _origin(target),
                      "reference_origin": _origin(ref), "target_steps": target.history,
                      "reference_steps": ref.history}
            if table == "comparisons":
                yield {**fields, "x_unit": "cm^-1", "height_unit": target.kind,
                       "area_unit": target.kind + "·cm^-1"}
            else:
                yield from _curve(item, fields)
        return
    if table == "qc":
        for err in out["errors"]:
            names = err["sample"]
            if isinstance(names, str):
                names = [names]
            if samples is None or (names and set(names) <= set(samples)):
                yield {**tag, **err}
        for name, row in rows.items():
            for code in row["warnings"]:
                yield {**tag, "sample": name, "operation": "warning", "code": code}
        return
    for name, row in rows.items():
        base = {**tag, "sample": name, **_origin(row["raw"])}
        if table in {"raw", "curves", "baseline"}:
            if table == "baseline":
                for i, curve in enumerate(row["baselines"], 1):
                    yield from _curve(curve, {**base, "baseline": i, "steps": curve.history})
            elif table == "raw" or step is not None or "spectrum" in row:
                curve = row.get("original", row["raw"]) if table == "raw" else stage(row, step)
                yield from _curve(curve, {**base, "steps": curve.history})
        elif table == "baseline_qc":
            for i, diag in enumerate(row.get("diagnostics", []), 1):
                summary = {k: v for k, v in diag.items() if k not in {"weights", "tol_history"}}
                yield {**base, "baseline": i, "method": "asls", **summary}
        elif table in {"peaks", "candidates", "bands", "measurement_peaks"}:
            field = "peaks" if table == "candidates" else table
            for value in row.get(field, []):
                if table not in {"peaks", "measurement_peaks"} or value["selected"]:
                    s = row["detected"] if field == "peaks" else row["spectrum"]
                    yield {**base, **value, "x_unit": "cm^-1", "steps": s.history}
        elif table in {"fit", "areas"} and "fit_failure" in row:
            yield {**base, "status": "failed", "issues": [row["fit_failure"]],
                   "area": None, "area_window": None}
        elif table in {"fit", "areas", "components"} and "fit" in row:
            fit = row["fit"]
            fields = {**base, "status": fit["status"], "issues": fit["issues"],
                      "range_cm-1": fit["range"], "intensity_unit": fit["kind"],
                      "area_unit": fit["kind"] + "·cm^-1"}
            if table == "components":
                for i, x in enumerate(fit["x"]):
                    yield {**fields, "wavenumber_cm-1": x, "observed": fit["y"][i],
                           "total": fit["total"][i], "residual": fit["residual"][i],
                           **{"peak_" + str(p["id"]): c[i]
                              for p, c in zip(fit["peaks"], fit["components"])}}
            for index, peak in enumerate(fit["peaks"]):
                if table == "areas":
                    yield {**fields, **{k: peak[k] for k in ("id", "shape", "area", "area_window")}}
                elif table == "fit":
                    yield {**fields, **peak, "converged": fit["converged"], "rmse": fit["rmse"],
                           "nfev": fit["nfev"], "initial": fit["config"]["peaks"][index],
                           "direct_integral": fit["integral"], "steps": row["spectrum"].history}


def _value(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _write(path, table, factory):
    suffix = path.suffix.lower()
    with (path.open("w", encoding="utf-8-sig", newline="") if suffix == ".csv"
          else path.open("wb")) as stream:
        _write_stream(stream, suffix, table, factory)


def _write_stream(stream, suffix, table, factory):
    columns = {}
    count = 0
    for record in factory():
        columns.update(dict.fromkeys(record))
        count += 1
    if not count:
        raise AnalysisError("empty_table", "没有符合条件的结果行")
    def rows():
        for record in factory():
            yield [_value(record.get(k)) for k in columns]
    if suffix == ".csv":
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows())
    else:
        from openpyxl import Workbook
        if count > 1048575 or len(columns) > 16384:
            raise AnalysisError("excel_limit", "超出工作表容量，请分开导出或选择 CSV")
        book = Workbook(write_only=True)
        sheet = book.create_sheet(table)
        sheet.freeze_panes = "B2"
        sheet.append(list(columns))
        try:
            for row in rows():
                if any(isinstance(v, str) and len(v) > 32767 for v in row):
                    raise AnalysisError("excel_limit", "单元格过长，请选择 CSV")
                sheet.append(row)
            book.save(stream)
        finally:
            book.close()


def export(out, path, *, table=None, samples=None, step=None, **options):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".png" and table is None:
        with fresh_file(path) as tmp:
            render(out, tmp, samples=samples, step=step, **options)
    elif suffix in {".csv", ".xlsx"} and table in TABLES:
        if table == "template":
            from .templates import write_template
            write_template(path, _single(choose(out, samples), "fit")["fit"]["config"])
            return
        with fresh_file(path) as tmp:
            _write(tmp, table, lambda: records(out, table, samples=samples, step=step))
    else:
        raise AnalysisError("invalid_export", "请指定 PNG，或为 CSV、XLSX 选择数值表")


def export_bytes(out, fmt, *, table=None, **options):
    """Serialize a worker result. Only the host chooses and publishes the destination."""
    if fmt == "png" and table is None:
        with BytesIO() as buffer:
            render(out, buffer, **options)
            return buffer.getvalue()
    if fmt not in ("csv", "xlsx") or table not in TABLES:
        raise AnalysisError("invalid_export", "请指定 PNG，或为 CSV、XLSX 选择数值表")
    with (StringIO(newline="") if fmt == "csv" else BytesIO()) as buffer:
        if table == "template":
            from .templates import template_rows, write_rows
            config = _single(out["samples"], "fit")["fit"]["config"]
            write_rows(buffer, "." + fmt, template_rows(config))
        else:
            _write_stream(buffer, "." + fmt, table, lambda: records(out, table))
        data = buffer.getvalue()
        return data.encode("utf-8-sig") if fmt == "csv" else data
