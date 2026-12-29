"""Rebuild offline reference facts using xraydb 4.6.2, a build-only dependency."""

import json
from pathlib import Path

import xraydb

target = Path(__file__).resolve().parents[1] / "src/ghostxps/data"
target.mkdir(exist_ok=True)
# Elam edge energies are elemental search hints, never chemical-state assignments.
assert xraydb.__version__ == "4.6.2"
atomic = {}
for z in range(3, 99):
    el = xraydb.atomic_symbol(z)
    lines = {}
    for name, edge in xraydb.xray_edges(z).items():
        n = "KLMNOPQ".index(name[0]) + 1
        i = int(name[1:] or 1)
        level = f"{n}" + "spdfgh"[i // 2] + (str(2 * ((i - 1) // 2) + 1) + "/2" if i > 1 else "")
        if edge.energy >= 10:
            lines[level] = edge.energy
    atomic[el] = lines
(target / "edges.json").write_text(json.dumps(atomic, indent=2, sort_keys=True) + "\n")
