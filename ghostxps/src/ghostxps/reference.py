"""Read-only, versioned search. No dependency on an installed instrument application."""

import json
import math
from functools import lru_cache
from importlib.resources import files

from .model import XPSError

VERSION = "1.0.0"
XRAY = "https://github.com/xraypy/XrayDB"
CU = "https://www.surfacesciencewestern.com/wp-content/uploads/sia17_biesinger.pdf"
CE = "https://doi.org/10.1002/sia.7254"
PET = "https://doi.org/10.3390/nano16100615"
PHB = "https://doi.org/10.3390/polym14194197"
OX = "https://doi.org/10.1002/sia.70036"


@lru_cache(maxsize=1)
def _database():
    edges = json.loads(files(__package__).joinpath("data/edges.json").read_text(encoding="utf-8"))
    db = []

    def row(el, line, value, material, state, source, notes, energy="BE", kind="chemical"):
        key = f"{el}-{line}-{material or 'Elam'}-{value:g}".replace("/", "_")
        db.append(
            {
                "id": key,
                "element": el,
                "line": line,
                "energy": energy,
                "ev": value,
                "material": material,
                "state": state,
                "source": source,
                "notes": notes,
                "kind": kind,
                "conditions": "elemental_edge" if kind == "edge" else "see_source",
                "calibration": None,
            }
        )

    for el, lines in edges.items():
        for line, v in lines.items():
            row(
                el,
                line,
                v,
                None,
                None,
                XRAY,
                "XrayDB 4.6.2 Elam 吸收边，仅供粗筛。化学位移和能标条件未知。",
                kind="edge",
            )
    for compound, state, be, ke in [
        ("Cu", "Cu(0)", 932.63, 918.61),
        ("Cu2O", "Cu(I)", 932.18, 916.99),
        ("CuO", "Cu(II)", 933.76, 917.57),
        ("Cu(OH)2", "Cu(II)", 934.67, 916.25),
        ("CuCl", "Cu(I)", 932.34, 915.18),
        ("CuCl2", "Cu(II)", 935.30, 915.08),
    ]:
        row(
            "Cu",
            "2p3/2",
            be,
            compound,
            state,
            CU,
            "Biesinger 2017 标准样。Cu(0) 与 Cu(I) 主峰接近，复核 LMM 和卫星结构。",
        )
        row(
            "Cu",
            "LMM",
            ke,
            compound,
            state,
            CU,
            "Biesinger 2017，俄歇动能，须核对能量种类。",
            energy="KE",
            kind="auger",
        )
    row(
        "Cu", "2p3/2", 941.66, "CuO", "Cu(II)", CU, "卫星结构示例，不作独立价态。", kind="satellite"
    )
    for material, state, values in [
        ("CeO2", "Ce(IV)", [882.5, 889.2, 898.3, 901.2, 907.8, 917.0]),
        ("Ce2O3", "Ce(III)", [880.7, 885.6, 899.2, 903.9]),
    ]:
        for v in values:
            row("Ce", "3d", v, material, state, CE, "多重终态有重叠，单峰不足以定价态。")
    for state, v in [("C-C/C-H", 284.8), ("C-O", 286.4), ("O-C=O", 288.75)]:
        row("C", "1s", v, "PET", state, PET, "聚酯文献示例，不作自动荷电参照。")
    for el, state, v in [
        ("C", "C-C", 284.78),
        ("C", "C-O", 286.35),
        ("C", "C=O", 288.71),
        ("O", "C=O", 531.91),
        ("O", "C-O", 533.26),
    ]:
        row(el, "1s", v, "PHB", state, PHB, "PHB 试样 P1 文献示例。")
    for comp, v in [("SiO2", 532.7), ("TiO2", 529.8)]:
        row("O", "1s", v, comp, "oxide", OX, "O 1s 不同氧化物示例，结合阳离子谱核实。")
    for material, value in [("CaCO3", 347.2), ("Ca3(PO4)2", 347.4)]:
        row(
            "Ca",
            "2p3/2",
            value,
            material,
            "Ca(II)",
            "https://www.thermofisher.com/us/en/home/materials-science/learning-center/periodic-table/alkaline-earth-metal/calcium.html",
            "Thermo Fisher，参考值，不用于能标校正。",
        )
    row(
        "N",
        "1s",
        399.5,
        "amide",
        "amide",
        "https://application.wiley-vch.de/contents/jc_2002/2007/z603618_s.pdf#page=18",
        "Figure S11，酰胺氮实例。",
    )
    # Derived maxima, not raw measurements or prescribed fits.
    for el, line, ev in [("N", "1s", 407.75), ("O", "1s", 533.45), ("Ce", "3d", 887.05)]:
        row(
            el,
            line,
            ev,
            "Ce(NO3)3.6H2O",
            {"Ce": "Ce(III)", "O": "oxygen", "N": "nitrate"}[el],
            "https://spectroscopyhub.com/measurements/cfb5dfbf-e4bc-46d9-a2db-ecf01c67ca0f",
            "HarwellXPS / Mark Isaacs，CC BY。1486.69 eV 减动能，平滑 σ=2 通道后的名义峰顶，未另行校正。",
            kind="observed",
        )
    return tuple(db)


def _norm(text):
    return (text or "").replace(" ", "").casefold()


def lookup(
    *,
    element=None,
    line=None,
    material=None,
    state=None,
    energy=None,
    region=None,
    ev=None,
    tolerance=None,
    id=None,
    detail=False,
):
    """Inclusive search. Energies are in eV; an inverse search must specify BE or KE."""
    if any(
        v is not None and (not isinstance(v, str) or not v.strip())
        for v in (element, line, material, state, id)
    ):
        raise XPSError("query", "元素、谱线、材料、化学态和条目号必须为非空字符串")
    if type(detail) != bool:
        raise XPSError("query", "detail 必须是布尔值")
    if energy not in (None, "BE", "KE") or (
        energy is None and (region is not None or ev is not None)
    ):
        raise XPSError("energy", "反查须明确 BE 或 KE")
    if ev is not None:
        if tolerance is None or not math.isfinite(tolerance) or tolerance < 0 or region is not None:
            raise XPSError("range", "单点反查需要非负容差，不能另选区间")
        region = [ev - tolerance, ev + tolerance]
    elif tolerance is not None:
        raise XPSError("range", "容差必须与能量值配对")
    if region is not None and (len(region) != 2 or not all(map(math.isfinite, region))):
        raise XPSError("range", "区间需要两个有限能量值")
    db = _database()
    result = {"version": VERSION, "unit": "eV"}
    if not any([element, line, material, state, energy, id]):
        return dict(
            result,
            status="coverage",
            rows=len(db),
            elements=sorted({r["element"] for r in db}),
            materials=sorted({r["material"] for r in db if r["material"]}),
            scope="Li–Cf 元素吸收边 ≥10 eV 粗筛，化学态仅覆盖所列材料中的已引条目",
        )
    rows = []
    for field, value in [
        ("element", element),
        ("material", material),
        ("state", state),
        ("id", id),
    ]:
        if value and not any(_norm(value) == _norm(r[field]) for r in db):
            return dict(result, status="not_covered", field=field, rows=[])
    for r in db:
        if any(
            value and _norm(value) != _norm(r[field])
            for field, value in [
                ("element", element),
                ("material", material),
                ("state", state),
                ("energy", energy),
                ("id", id),
            ]
        ):
            continue
        if line and not _norm(r["line"]).startswith(_norm(line)):
            continue
        if region is not None and not min(region) <= r["ev"] <= max(region):
            continue
        rows.append(
            dict(r)
            if detail or id
            else {k: v for k, v in r.items() if k not in ("source", "notes", "calibration")}
        )
    rows.sort(key=lambda r: (abs(r["ev"] - ev) if ev is not None else r["ev"], r["id"]))
    if detail or id:
        for r in rows:
            r["overlaps"] = [
                other["id"]
                for other in db
                if other["energy"] == r["energy"]
                and other["id"] != r["id"]
                and abs(other["ev"] - r["ev"]) <= 1.0
            ]
            r["overlap_ev"] = 1.0
            if r["kind"] == "edge" and "/" in r["line"]:
                pair = [
                    other
                    for other in db
                    if other["kind"] == "edge"
                    and other["element"] == r["element"]
                    and other["line"][:2] == r["line"][:2]
                    and other["id"] != r["id"]
                ]
                if len(pair) == 1:
                    r["split_ev"] = round(abs(r["ev"] - pair[0]["ev"]), 6)
    return dict(result, status="matches" if rows else "no_match", rows=rows)
