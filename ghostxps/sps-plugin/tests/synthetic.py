"""Generate only constructed spectra. All numbers are independent test inputs."""

import json
import math
from pathlib import Path

CONFIG = {
    "region": [280, 292],
    "background": "linear",
    "mode": "optimize",
    "peaks": [
        {"id": "P1", "shape": "gaussian", "center": 284.5, "fwhm": 1.0, "height": 950},
        {"id": "P2", "shape": "gaussian", "center": 287.0, "fwhm": 1.3, "height": 480},
    ],
}


def vamas(target, *, delta=0, survey=False, duplicate=False, kinetic=False):
    experiment = [
        "VAMAS Surface Chemical Analysis Standard Data Transfer Format 1988 May 4",
        "Synthetic",
        "Test instrument",
        "Test",
        "GhostXPS",
        0,
        "NORM",
        "REGULAR",
        1,
        0,
        0,
        0,
        0,
        0,
        2 if duplicate else 1,
    ]
    if survey:
        start, step, n = 800, -0.25, 3201
        components = [(284.75, 2.2, 550), (531.25, 2.5, 760)]
    else:
        start, step, n = 292, -0.025, 481
        components = [(284.75 + delta, 1.15, 1000), (286.85 + delta, 1.45, 510)]
    axis = [start + i * step for i in range(n)]
    y = [
        42
        + 0.25 * (x - 280)
        + 0.18 * math.sin(i * 1.37)
        + sum(h * 2 ** (-4 * ((x - c) / w) ** 2) for c, w, h in components)
        for i, x in enumerate(axis)
    ]
    block = [
        "synthetic scan",
        "S",
        2026,
        12,
        26,
        0,
        0,
        0,
        0,
        0,
        "XPS",
        "Al K-alpha",
        1486.6,
        150,
        2,
        2,
        45,
        0,
        "FAT",
        20,
        1,
        4.1,
        0,
        2,
        2,
        0,
        90,
        "Survey" if survey else "C",
        "none" if survey else "1s",
        -1,
        "Kinetic Energy" if kinetic else "Binding Energy",
        "eV",
        start,
        step,
        1,
        "Counts",
        "counts",
        "pulse counting",
        10,
        1,
        0,
        "1e37",
        0,
        0,
        0,
        n,
        min(y),
        max(y),
        *y,
    ]
    target.write_text(
        "\n".join(
            map(
                str,
                [
                    *experiment,
                    *block,
                    *(block if duplicate else []),
                    "end of experiment",
                ],
            )
        )
        + "\n", encoding="utf-8", newline=""
    )


if __name__ == "__main__":
    here = Path(__file__).resolve().parents[1] / "dist/verification/synthetic"
    here.mkdir(exist_ok=True, parents=True)
    vamas(here / "C1s.vms")
    vamas(here / "second.vms", delta=0.23)
    vamas(here / "survey.npl", survey=True)
    vamas(here / "twice.vms", duplicate=True)
    vamas(here / "kinetic.vms", kinetic=True)
    (here / "fit.json").write_text(json.dumps(CONFIG, ensure_ascii=False, indent=2))
