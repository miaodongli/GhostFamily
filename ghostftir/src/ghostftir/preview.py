"""Headless previews. Presentation never mutates sampled intensities."""
from __future__ import annotations

import numpy as np

from .core import AnalysisError
from .application import stage

COLORS = ("#006D77", "#C05127", "#5450A0", "#237AAF", "#AA447A", "#719428")
LABELS = {"percent": "Transmittance (%)", "transmittance": "Transmittance (fraction)",
          "absorbance": "Absorbance", "normalized": "Relative intensity",
          "derivative1": "First derivative (per cm⁻¹)", "derivative2": "Second derivative (per cm⁻¹)"}
VIEWS = {"raw": "Original spectra", "spectrum": "Processed spectra", "stack": "Stacked spectra",
         "candidates": "Candidate peaks", "peaks": "Peak positions", "baseline": "Baseline correction",
         "difference": "Difference spectra", "fit": "Peak decomposition"}


def choose(out, names):
    if names is None:
        return out["samples"]
    if not names or set(names) - out["samples"].keys():
        raise AnalysisError("missing_sample", "请选择已有的样品")
    return {name: out["samples"][name] for name in names}


def _single(rows, key):
    valid = [row for row in rows.values() if row.get(key)]
    if len(valid) != 1:
        raise AnalysisError("select_sample", "请指定一条含所需结果的谱")
    return valid[0]


def _labels(ax, s, peaks, max_labels, window, candidates=False):
    if candidates:
        rejected = [p["position"] for p in peaks if not p["selected"] and
                    (not window or min(window) <= p["position"] <= max(window))]
        if rejected:
            ax.scatter(rejected, np.interp(rejected, s.x, s.y), s=21, zorder=3,
                       facecolors="none", edgecolors="#718490", linewidths=.85,
                       label="Filtered" if "Filtered" not in ax.get_legend_handles_labels()[1] else None)
    chosen = sorted((p for p in peaks if p["selected"] and
                     (not window or min(window) <= p["position"] <= max(window))),
                    key=lambda p: -p["prominence"])
    if not chosen:
        return
    x = [p["position"] for p in chosen]
    y = np.interp(x, s.x, s.y)
    ax.scatter(x, y, s=16, color="#D36A2E", zorder=4, linewidth=0,
               label="Selected" if candidates and "Selected" not in ax.get_legend_handles_labels()[1] else None)
    span = np.ptp(s.x if window is None else window)
    tagged = []
    for pos, val in zip(x, y):
        if len(tagged) >= max_labels:
            break
        if not any(abs(pos - q) < 0.063 * span for q in tagged):
            ax.annotate(f"{pos:.1f}", (pos, val), textcoords="offset points",
                        xytext=(0, 9), ha="center", fontsize=8, color="#233B49")
            tagged.append(pos)


def make_figure(out, *, view="spectrum", samples=None, region=None, step=None, max_labels=8):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    if view not in VIEWS or max_labels < 0:
        raise AnalysisError("invalid_view", "请选择预览类型和有效标记数")
    rows = choose(out, samples)
    fig = Figure(figsize=(10.4, 5.8), dpi=150, facecolor="white")
    FigureCanvasAgg(fig)
    residual = None
    if view == "fit":
        ax, residual = fig.subplots(2, sharex=True, height_ratios=(4, 1), gridspec_kw={"hspace": .12})
    else:
        ax = fig.subplots()
    fig.subplots_adjust(top=.80, left=.106, right=.968, bottom=.14)
    title = VIEWS[view]
    kind = None
    axes = []
    if view == "fit":
        fit = _single(rows, "fit")["fit"]
        x = np.array(fit["x"])
        axes.append(x)
        kind = fit["kind"]
        title += "   /   " + fit["name"]
        if fit["status"] != "ok":
            title += "   ·   Review required"
        ax.plot(x, fit["y"], label="Input", color="#192F42", lw=2.1, zorder=3)
        ax.plot(x, fit["total"], label="Model", color="#D45324", lw=1.5, ls="--", zorder=4)
        for i, (component, peak) in enumerate(zip(fit["components"], fit["peaks"])):
            color = COLORS[(i + 2) % len(COLORS)]
            ax.fill_between(x, component, color=color, alpha=.09)
            ax.plot(x, component, color=color, label=f"{peak['id']}  {peak['center']:.1f}", lw=1.25)
        residual.axhline(0, color="#A6B1BE", lw=1)
        residual.plot(x, fit["residual"], color=COLORS[0], lw=1)
        residual.set_ylabel("Residual", fontsize=9)
    elif view == "baseline":
        row = _single(rows, "baselines")
        base = row["baselines"][-1]
        idx = max(i for i, s in enumerate(row["stages"]) if s.history[-1]["op"] in {"asls", "baseline"})
        original = stage(row, idx)
        kind = base.kind
        diag = row["diagnostics"][-1]
        title += "   /   " + base.name
        if diag.get("method"):
            title += "   ·   " + diag["method"]
        for regions, label, color in (
                (diag.get("auto_regions", []), "Auto region", "#269a9d"),
                (diag.get("recipe", {}).get("protect", []), "Protected", "#8967ba")):
            for j, (lo, hi) in enumerate(regions):
                ax.axvspan(lo, hi, alpha=.10, facecolor=color, label=label if j == 0 else None)
        if diag.get("anchor_points"):
            x, y = zip(*diag["anchor_points"])
            ax.scatter(x, y, marker="D", color=COLORS[1], s=22, zorder=5, label="Anchors")
        for i, (s, label) in enumerate(zip([original, base, stage(row, idx+1)],
                                           ["Input", "Baseline", "Corrected"])):
            axes.append(s.x)
            ax.plot(s.x, s.y, lw=1.45, ls="--" if i == 1 else "-", color=COLORS[i], label=label)
    else:
        if view == "difference":
            lines = [(s, []) for s in out["differences"]
                     if s.meta["target"] in rows and s.meta["reference"] in rows]
            ax.axhline(0, color="#A6B1BE", lw=1, ls="--")
        elif view in {"peaks", "candidates"}:
            lines = [(r["detected"], r["peaks"]) for r in rows.values() if "detected" in r]
        else:
            if view == "raw":
                lines = [(r.get("original", r["raw"]), []) for r in rows.values()]
            else:
                lines = [(stage(row, step), []) for row in rows.values()
                         if step is not None or "spectrum" in row]
        if not lines:
            raise AnalysisError("empty_view", "当前结果没有可预览的曲线")
        kinds = {s.kind for s, _ in lines}
        if len(kinds) != 1:
            raise AnalysisError("mixed_units", "请先统一纵轴单位或分开查看")
        kind = kinds.pop()
        shift = 0.0
        if view == "stack":
            shift = float(np.ptp([v for s, _ in lines for v in (s.y.min(), s.y.max())])) or 1.
            shift *= 1.12
        for i, (s, marks) in enumerate(lines):
            axes.append(s.x)
            ax.plot(s.x, s.y + i * shift, label=s.name, lw=1.35, color=COLORS[i % len(COLORS)])
            if marks:
                _labels(ax, s, marks, max_labels, region, view == "candidates")
    if region is not None:
        lo, hi = sorted(region)
        if (not np.isfinite([lo, hi]).all() or lo == hi or
                not any(np.any((x >= lo) & (x <= hi)) for x in axes)):
            raise AnalysisError("empty_region", "显示区间内没有采样点")
        ax.set_xlim(hi, lo)
        for pane in fig.axes:
            visible = []
            for line in pane.lines:
                if line.get_transform() != pane.transData:
                    continue
                x, y = line.get_data(orig=False)
                visible.extend(y[(x >= lo) & (x <= hi)])
            if visible:
                margin = (np.ptp(visible) or max(1, abs(visible[0])) * .05) * .16
                pane.set_ylim(min(visible) - margin, max(visible) + margin)
    else:
        ax.invert_xaxis()
        ax.margins(x=.015, y=.15)
    caption = LABELS.get(kind, kind)
    if view == "difference":
        caption = "Δ " + caption
    ax.set_ylabel(caption + (" + display offset" if view == "stack" else ""), labelpad=10)
    fig.axes[-1].set_xlabel("Wavenumber (cm⁻¹)", labelpad=10)
    for pane in fig.axes:
        pane.spines[["top","right"]].set_visible(False)
        pane.spines[["left","bottom"]].set_color("#CBD4D9")
        pane.grid(axis="y", color="#E5EBEE", lw=.8)
        pane.set_axisbelow(True)
        pane.tick_params(colors="#425563", labelsize=9, length=3, pad=5)
    handles, _ = ax.get_legend_handles_labels()
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=min(len(handles), 6),
              fontsize=9, frameon=False, borderaxespad=0, handlelength=2.4)
    ax.set_title(title, loc="left", fontsize=16, color="#132E42", weight="bold",
                 pad=12, y=1.04 + .07 * ((len(handles) + 5) // 6), parse_math=False)
    return fig


def render(out, path, **options):
    from matplotlib import rc_context
    from matplotlib.font_manager import fontManager
    fonts = {f.name for f in fontManager.ttflist}
    families = [name for name in ("DejaVu Sans", "Noto Sans CJK SC", "Noto Sans CJK JP", "Microsoft YaHei") if name in fonts]
    with rc_context({"text.parse_math": False, "font.family": families,
                     "axes.unicode_minus": True}):
        fig = make_figure(out, **options)
        fig.savefig(path, format="png", bbox_inches="tight", pad_inches=.24, dpi=150)
        fig.clear()
