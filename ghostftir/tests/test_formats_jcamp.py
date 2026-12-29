"""JCAMP 合成样例。编码前手工固定 X、Y，避免用读取器反推参考值。"""

import numpy as np
import pytest

from ghostftir.core import AnalysisError
from ghostftir.readers import read_spectra


def _single(lines, layout="XYDATA=(X++(Y..Y))", count=6):
    return f"""##TITLE=sample
##JCAMP-DX=5.01
##DATA TYPE=INFRARED SPECTRUM
##XUNITS=1/CM
##YUNITS=ABSORBANCE
##FIRSTX=1000
##LASTX=995
##XFACTOR=0.5
##YFACTOR=0.01
##NPOINTS={count}
##{layout}
{lines}
##END=
"""


@pytest.mark.parametrize("lines", [
    "2000 10 12 14\n1994 16 15 14",
    "2000+10+12+14+16+15+14",
    "2000A0A2A4A6A5A4",
    "2000A0KKKjj",
    "2000A0KUjT",
    "2000A0KK\n1996A4Kjj\n1990A4",
])
def test_incremental_scaled_and_compressed(tmp_path, lines):
    p = tmp_path / "synthetic.jdx"
    p.write_text(_single(lines))
    out, = read_spectra(p)
    np.testing.assert_array_equal(out.x, [995, 996, 997, 998, 999, 1000])
    np.testing.assert_allclose(out.y, [.14, .15, .16, .14, .12, .10], atol=1e-12, rtol=0)
    assert out.kind == "absorbance" and out.meta["original_direction"] == "descending"


def test_compound_xy_pairs(tmp_path):
    p = tmp_path / "synthetic.DX"
    first = _single("2000A0U@U")
    second = _single("2000,1; 1997,3\n1990,7", "XYPOINTS=(XY..XY)", 3)
    p.write_text("##TITLE=synthetic\n##DATA TYPE=LINK\n##BLOCKS=2\n" + first + second + "##END=\n")
    a, b = read_spectra(p)
    np.testing.assert_array_equal(a.y, [0, 0, 0, .1, .1, .1])
    np.testing.assert_array_equal(b.x, [995, 998.5, 1000])
    np.testing.assert_allclose(b.y, [.07, .03, .01], atol=1e-12, rtol=0)
    assert a.meta["block"] == 1 and b.meta["block"] == 2
    selected, = read_spectra(p, block=2)
    np.testing.assert_array_equal(selected.x, b.x)
    p.write_text(p.read_text().replace("##BLOCKS=2", "##BLOCKS=3"))
    with pytest.raises(AnalysisError, match="子块数"):
        read_spectra(p)


@pytest.mark.parametrize(("sample", "code"), [
    (_single("2000A0KUjS"), "point_count"),
    (_single("2000A0KK\n1996A2Kjj"), "invalid_checkpoint"),
    (_single("2000A0KK\n1997A4Kjj"), "invalid_axis"),
    (_single("2000A0KUjT").replace("##END=", ""), "invalid_block"),
    (_single("2000A0KZ999999"), "point_count"),
    (_single("2000A0!"), "unsupported_encoding"),
    (_single("2000,3 1990,5", "PEAK TABLE=(XY..XY)"), "peak_table_only"),
    (_single("2000,3 1990,5 1988", "XYPOINTS=(XY..XY)"), "unsupported_encoding"),
    (_single("2000 1 2 3 4 5 6").replace("ABSORBANCE", "TRANSMITTANCE"),
     "intensity_kind_required"),
    (_single("2000 1 2 3 4 5 6").replace("ABSORBANCE", "REFLECTANCE"),
     "unsupported_intensity"),
])
def test_invalid_block_reports_reason(tmp_path, sample, code):
    p = tmp_path / "synthetic.jdx"
    p.write_text(sample)
    with pytest.raises(AnalysisError) as err:
        read_spectra(p)
    assert err.value.code == code


@pytest.mark.parametrize(("lines", "start"), [
    ("2000E2KKKjj", .52),
    ("2000e2KKKjj", -.52),
    ("2.0E3 5.2E1 +54 +56 +58 +57 +56", .52),
])
def test_first_squeezed_digit_five_or_exponential_anchor(tmp_path, lines, start):
    p = tmp_path / "exponent.jdx"
    p.write_text(_single(lines))
    out, = read_spectra(p)
    np.testing.assert_allclose(out.y, start + np.array([.04, .05, .06, .04, .02, .0]),
                               atol=1e-12, rtol=0)


@pytest.mark.parametrize("tail", ["", "##END=\n##END=\n"])
def test_compound_requires_matching_outer_end(tmp_path, tail):
    p = tmp_path / "link.dx"
    p.write_text("##TITLE=a\n##DATA TYPE=LINK\n##BLOCKS=1\n" + _single("2000A0KUjT") + tail)
    with pytest.raises(AnalysisError) as exc:
        read_spectra(p)
    assert exc.value.code == "invalid_block"
