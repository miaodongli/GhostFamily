import io
import json
import subprocess
import sys

import numpy as np
import pytest

from ghostxps import (
    Analysis,
    Spectrum,
    XPSError,
    analyze,
    lookup,
    quantify,
    read,
    survey,
)
from ghostxps.cli import main

X = np.linspace(0, 100, 1001)
Y = sum(v * np.maximum(1 - np.abs(X - c) / 2, 0) for c, v in zip([15, 45, 80], [60, 30, 10]))
S = Spectrum(X, Y, "sim", "BE", "cps")
LINES = [
    {"element": el, "line": "1s", "q": True, "region": [v - 4, v + 4], "rsf": 2}
    for el, v in zip("CON", [15, 45, 80])
]
PEAKS = [{"id": "A", "shape": "gaussian", "center": 15, "fwhm": 1.5, "height": 40}]


def test_axes():
    calibrated = S.calibrate(observed=15, target=17)
    assert np.array_equal(calibrated.axis, X + 2)
    assert np.array_equal(calibrated.calibrate(offset=2).axis, calibrated.axis)
    assert np.array_equal(calibrated.calibrate(offset=0).axis, X)
    assert np.array_equal(S.y, Y)
    with pytest.raises(ValueError):
        S.y[0] = 1
    with pytest.raises(XPSError):
        S.calibrate(observed=15, target=16, offset=5)


def test_survey_and_order():
    a = survey(S)
    b = survey(Spectrum(X[::-1], Y[::-1], "sim", "BE", "cps"))
    assert a == b
    assert [p["ev"] for p in a["peaks"]] == [15, 45, 80]
    assert "atomic_percent" not in str(a)
    sparse = survey(Spectrum(X + 1e6, Y, "sim", "BE", "cps"))
    assert not any(r["candidates"] for r in sparse["peaks"])


def test_quantification():
    def run(s=S, rows=LINES, **kw):
        return quantify(s, lines=rows, rsf_source="synthetic", **kw)

    draft = run()
    assert "atomic_percent" not in str(draft)
    token = draft["confirmation"]
    done = run(confirm=token)
    np.testing.assert_allclose([r["atomic_percent"] for r in done["lines"]], [60, 30, 10])
    out = [*LINES[:2], dict(LINES[2], q=False)]
    for change in ({"rows": out}, {"s": S.calibrate(offset=1)}, {"window": 2}):
        with pytest.raises(XPSError, match="重新确认"):
            run(confirm=token, **change)
    done = run(rows=out, confirm=run(rows=out)["confirmation"])
    assert done["lines"][0]["atomic_percent"] == pytest.approx(200 / 3)
    assert "atomic_percent" not in done["lines"][2]
    for rows in [[dict(r, q=False) for r in LINES], [*LINES[:2], dict(LINES[2], rsf=None)]]:
        assert run(rows=rows)["status"] == "area_only"
        assert "atomic_percent" not in str(run(rows=rows, confirm=run(rows=rows)["confirmation"]))
    assert quantify(S, lines=LINES)["status"] == "area_only"
    with pytest.raises(XPSError):
        run(rows=[dict(LINES[0], element=""), LINES[1]])
    with pytest.raises(XPSError):
        run(rows=[LINES[0], LINES[0]])


def test_reference_coverage():
    assert len(lookup()["elements"]) == 96
    assert lookup(element="Unobtainium")["status"] == "not_covered"
    assert lookup(element="C", energy="BE", region=[800, 801])["status"] == "no_match"
    assert lookup(material="PET", line="1s", state="C-O")["rows"][0]["ev"] == 286.4
    assert len(lookup(element="Ce", material="Ce2O3", line="3d", state="Ce(III)")["rows"]) == 4
    assert (
        lookup(element="Ce", material="Ce(NO3)3.6H2O", state="Ce(III)")["rows"][0]["kind"]
        == "observed"
    )
    assert lookup(energy="KE", ev=916.99, tolerance=0)["rows"][0]["line"] == "LMM"
    with pytest.raises(XPSError):
        lookup(ev=932, tolerance=2)
    cu = lookup(element="Cu", line="2p", energy="BE", ev=932.4, tolerance=1)
    assert len(cu["rows"]) >= 3
    hit = lookup(id=cu["rows"][0]["id"])["rows"][0]
    assert hit["source"].startswith("https:") and hit["overlaps"]
    assert len({r["id"] for r in lookup(energy="BE")["rows"]}) == len(lookup(energy="BE")["rows"])


@pytest.mark.parametrize("ext", [".csv", ".txt", ".xls", ".xlsx", ".vgd", ".vgp", ".vms", ".npl"])
def test_renamed_input(tmp_path, ext):
    file = tmp_path / ("fake" + ext)
    file.write_bytes(b"0,1\n1,2\n2,3")
    with pytest.raises(XPSError):
        read(file)


def test_temporary_results(tmp_path):
    with Analysis() as a:
        params = {"region": [9, 20], "peaks": PEAKS}
        pre = a.calculate(S, "fit", mode="preview", **params)
        assert "peaks" not in pre and pre["status"] == "draft"
        fixed = a.calculate(S, "fit", **params)
        key = fixed["result_id"]
        bad = a.calculate(S, "fit", mode="optimize", max_nfev=1, **params)
        assert bad["status"] == "not_converged"
        with pytest.raises(XPSError):
            a.compare(key, bad["result_id"])
        with pytest.raises(XPSError):
            a.calculate(S, "fit", region=[0, 1], peaks=PEAKS)
        opt = a.calculate(S, "fit", mode="optimize", **params)
        assert a.compare(key, opt["result_id"])["comparison"] == "settings"
        assert fixed == a.result(key)
        fixed["peaks"].clear()
        assert a.result(key)["peaks"]
        path = tmp_path / "fit.json"
        a.export(key, path)
        with pytest.raises(XPSError):
            a.export(key, path)
        assert json.loads(path.read_bytes()) == a.result(key)
        assert not {"x", "y", "components", "residual", "envelope"} & a.result(key).keys()
        png = tmp_path / "fit.png"
        a.export(key, png, plot=True)
        from PIL import Image

        with Image.open(io.BytesIO(png.read_bytes())) as im:
            im.verify()
    with pytest.raises(XPSError):
        a.result(key)


def test_light_help():
    cmd = "from ghostxps.cli import main; import sys; assert main(['help','fit','mix'])==0; assert not set(sys.modules)&{'numpy','scipy','matplotlib','olefile'}"
    assert (
        subprocess.run([sys.executable, "-c", cmd], check=False, capture_output=True).returncode
        == 0
    )


def test_ref_cli(capsys):
    assert main(["reference", "--params", '{"element":"Cu"}']) == 0
    assert json.loads(capsys.readouterr().out) == analyze("reference", element="Cu")
    assert main(["help", "not_a_command"]) == 2


def test_same_identifier_different_measurements():
    with Analysis() as a:
        records = []
        for signal in (Y, Y * 2):
            s = Spectrum(X, signal, "same", "BE", "cps", id="shared")
            records.append(a.calculate(s, "fit", region=[10, 20], peaks=PEAKS))
        x, y = records
        assert x["result_id"] != y["result_id"]
        assert x == a.result(x["result_id"])
        with pytest.raises(XPSError):
            a.compare(x["result_id"], y["result_id"])
        assert not {"start", "end"} & x["background_info"].keys()
        q = a.calculate(S, "quantify", lines=LINES)
        assert all(not {"start", "end"} & r["background_info"].keys() for r in q["lines"])


def test_ke_search():
    s = Spectrum(1486.6 - 269.8 - X, Y, "ke", "KE", "counts", meta={"photon_ev": 1486.6})
    p = survey(s)["peaks"][0]
    assert p["candidates"][0]["element"] == "C"
    assert p["candidates"][0]["reference_energy"] == "BE"
    assert p["ev"] == pytest.approx(1486.6 - 284.8)
    assert survey(Spectrum(s.x, Y, "ke", "KE", "counts"))["warnings"]
    with pytest.raises(XPSError):
        lookup(element=3)


def test_group_review():
    with Analysis() as job:
        opts = {"region": [10, 20], "peaks": [dict(PEAKS[0], group="A")]}
        a = job.calculate(S, "fit", **opts)["result_id"]
        second = Spectrum(X, Y * 1.25, "B", "BE", "cps")
        b = job.calculate(second, "fit", **opts)["result_id"]
        assert job.compare(a, b, confirmed=True)["delta_groups"] == {"A": 0.0}
        c = job.calculate(second, "fit", region=[10, 20], peaks=[dict(PEAKS[0], group="B")])[
            "result_id"
        ]
        with pytest.raises(XPSError):
            job.compare(a, c, confirmed=True)
