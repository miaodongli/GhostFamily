"""Generate a small, entirely synthetic job in a fresh directory for local testing."""
import csv
import json
import math
from pathlib import Path
import sys

CENTERS = (1608, 1666, 1710)


def make_demo(directory):
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=False)
    samples = []
    for i, name in enumerate("ABCDE"):
        filename = f"{name}.csv"
        amplitudes = (.34 - i * .042, .16 + .047 * i, .31 + .071 * i)
        with (root / filename).open("x", newline="") as f:
            rows = csv.writer(f)
            rows.writerow(["Wavenumber (cm^-1)", "Absorbance"])
            for x in range(2000, 1299, -1):
                baseline = .06 + .00009 * (x - 1300) + .005 * i
                signal = sum(h * math.exp(-4 * math.log(2) * ((x - center) / width)**2)
                             for h, center, width in zip(amplitudes, CENTERS, (18, 26, 16)))
                rows.writerow([x, baseline + signal])
        samples.append({"id": name, "path": filename, "resolution_cm1": 2})
    job = {
        "inputs": samples,
        "steps": [{"op": "absorbance"}, {"op": "baseline"}],
        "peaks": {"min_spacing": 10},
        "bands": [{"region": [1690, 1740], "reference": [1580, 1630]}],
        "compare": {"mode": "reference", "reference": "A", "comparable": True,
                    "tolerance": 5, "difference": {"k": 1}},
        "fit": {"samples": ["C", "D"], "config": {
            "range": [1500, 1800],
            "peaks": [{"shape": "gaussian", "center": p, "height": .35, "fwhm": 20,
                       "bounds": {"center": [p - 8, p + 8], "fwhm": [8, 40]}}
                      for p in CENTERS]}}
    }
    (root / "job.json").write_text(json.dumps(job, indent=2), encoding="utf8")
    return job


if __name__ == "__main__":
    make_demo(sys.argv[1])
