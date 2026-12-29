"""Explicit local export. Plotting is isolated from numerical calculations."""

import json
import os
import tempfile
from io import BytesIO

from .model import XPSError


def _png(record, s, values):
    # Keep Matplotlib's generated configuration out of user directories.
    with tempfile.TemporaryDirectory(prefix="ghostxps-") as cache:
        old = os.environ.get("MPLCONFIGDIR")
        os.environ["MPLCONFIGDIR"] = cache
        try:
            from matplotlib.backends.backend_agg import FigureCanvasAgg
            from matplotlib.figure import Figure
        finally:
            if old is None:
                os.environ.pop("MPLCONFIGDIR", None)
            else:
                os.environ["MPLCONFIGDIR"] = old
    fig = Figure(figsize=(10.4, 6.2), dpi=145, layout="constrained")
    FigureCanvasAgg(fig)
    fit = record["operation"] == "fit"
    if fit:
        ax, aux = fig.subplots(2, 1, height_ratios=(4, 1), sharex=True)
    else:
        ax = aux = fig.subplots()
    for a in fig.axes:
        a.spines[["top", "right"]].set_visible(False)
        a.grid(axis="y", alpha=0.14)
        a.tick_params(labelsize=9)
    x, y = values.get("x", s.axis), values.get("y", s.y)
    ax.plot(x, y, color="#364653", lw=0.95, label="Measured", zorder=4)
    if fit:
        base = values["background"]
        ax.plot(
            x,
            base,
            ls="--",
            color="#735a47",
            lw=1,
            label=record["parameters"].get("background", "linear"),
        )
        colors = [
            "#007e8a",
            "#ce7126",
            "#6c69ac",
            "#298550",
            "#a24b72",
            "#4166ad",
            "#7a952b",
            "#d69512",
            "#30625d",
            "#925039",
        ]
        for i, (key, curve) in enumerate(values["components"].items()):
            color = colors[i % len(colors)]
            ax.fill_between(x, base, base + curve, color=color, alpha=0.11)
            ax.plot(x, base + curve, color=color, lw=1.3, label=key)
        ax.plot(x, values["envelope"], color="#df4b38", lw=1.6, label="Envelope", zorder=5)
        aux.axhline(0, color="#a4afb6", lw=1)
        aux.plot(x, values["residual"], lw=0.9, color="#16465e")
        aux.set_ylabel("Residual")
        ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1), fontsize=8, frameon=False)
    elif record["operation"] == "survey":
        annotated = []
        for row in record["peaks"][:12]:
            x0 = row["ev"]
            ax.axvline(x0, color="#137c7b", alpha=0.18, lw=0.9)
            if any(abs(x0 - prev) < 0.046 * (max(x) - min(x)) for prev in annotated):
                continue
            annotated.append(x0)
            hints = list(
                dict.fromkeys(c["element"] for c in row["candidates"] if c["kind"] != "edge")
            )
            label = (" " + "/".join(hints[:2]) + "?") if hints else ""
            ax.annotate(
                f"{x0:.1f}{label}",
                (x0, y[abs(x - x0).argmin()]),
                xytext=(1, 6),
                textcoords="offset points",
                rotation=65,
                fontsize=8,
                color="#146b62",
            )
        ax.margins(y=0.24)
    elif record["operation"] == "quantify":
        for line in record["lines"]:
            if line["q"]:
                ax.axvspan(*sorted(line["region"]), alpha=0.22, color="#36a79d")
    ax.set_xlim((max(x), min(x)) if s.energy == "BE" else (min(x), max(x)))
    ax.set_ylabel("Intensity (" + s.unit + ")")
    aux.set_xlabel(("Binding" if s.energy == "BE" else "Kinetic") + " energy (eV)")
    ax.set_title(
        f"{s.label}    /    {record['status']}", loc="left", color="#183d40", fontsize=13, pad=15
    )
    ax.set_title(f"Offset {s.shift:+.3f} eV", loc="right", fontsize=9, pad=15)
    buf = BytesIO()
    fig.savefig(buf, format="png", metadata={"Software": "GhostXPS"})
    fig.clear()
    return buf.getvalue()


def save(record, s, data, path, *, plot):
    if path.suffix.lower() != (".png" if plot else ".json"):
        raise XPSError("extension", "预览图用 .png，数值输出用 .json")
    if plot:
        payload = _png(record, s, data)
    else:
        payload = (
            json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode()
    try:
        with path.open("xb") as f:
            f.write(payload)
    except FileExistsError:
        raise XPSError("exists", "目标已存在，不覆盖原文件") from None
