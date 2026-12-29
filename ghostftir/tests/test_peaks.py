"""M2.5/7，M4.3/4，M5.2/5 的合成真值、误配和缺失情况。"""
import json
import numpy as np
import pytest

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.processing import asls, derivative, integrate, normalize
from ghostftir.peaks import detect_peaks, select_peaks, compare_peaks, measure, peak_qc


def triangle(x, center, height, width):
    return height * np.maximum(0., 1. - np.abs(x - center) / (width / 2))


def selected(rows):
    return [p["position"] for p in rows if p["selected"]]


@pytest.mark.parametrize("second,expected", [(1149, [1100]), (1150, [1150, 1100])])
@pytest.mark.parametrize("direction", [1, -1])
def test_physical_spacing_with_irregular_coordinates(second, expected, direction):
    s = Spectrum([1050, 1100, 1120, second, 1180][::direction], [0, 1, 0, .6, 0][::direction])
    candidates = detect_peaks(s)
    filtered = select_peaks(candidates, min_spacing=50)
    assert selected(filtered) == expected
    assert selected(candidates) == [second, 1100]
    if second == 1149:
        assert filtered[0]["reason"] == "min_spacing"
    assert filtered == detect_peaks(s, min_spacing=50)


def test_all_candidates_across_boundaries_no_historical_cap():
    x = np.arange(400., 4001.)
    y = np.zeros(len(x))
    positions = [*range(600, 1001, 25), 1500, 2000, 3000]
    y[np.isin(x, positions)] = 1.
    full = detect_peaks(Spectrum(x, y))
    assert selected(full) == positions[::-1]
    assert [p["region"] for p in full[:4]] == ["region_2", "region_3", "region_4", "region_5"]
    assert selected(select_peaks(full, region=[1500, 3000])) == [3000, 2000, 1500]
    assert selected(select_peaks(full, limit=1)) == [600]
    assert len(selected(full)) == 20
    assert all(p["reason"] == "below_prominence" for p in select_peaks(full, prominence=2))
    json.dumps(full, allow_nan=False)


def test_hidden_weak_peak_can_be_reselected_without_changing_raw():
    s = Spectrum([1, 2, 3, 4, 5], [0, .01, 0, 1, 0])
    peaks = detect_peaks(s)
    assert selected(peaks) == [4]
    assert peaks[1]["threshold"] == .05 and peaks[1]["reason"] == "below_prominence"
    assert selected(select_peaks(peaks, prominence=.005)) == [4, 2]
    np.testing.assert_array_equal(s.y, [0, .01, 0, 1, 0])


def test_height_is_not_prominence_and_minima_are_not_absorbance():
    s = Spectrum([1, 2, 3], [.4, 1., .5])
    peak, = detect_peaks(s)
    assert peak["prominence"] == .5
    assert peak["intensity"] == peak["height"] == 1
    valley, = detect_peaks(Spectrum(s.x, [100, 70, 99], "percent"))
    assert valley["position"] == 2 and valley["height"] is None
    assert valley["intensity"] == 70 and valley["polarity"] == "negative"


def test_drift_and_low_peak_independent_targets():
    x = np.arange(600., 2201.)
    y = np.linspace(.05, .21, len(x)) + .0002 * (-1.) ** np.arange(len(x))
    y += triangle(x, 900., .4, 20.) + triangle(x, 1700., .1, 60.)
    corrected = asls(Spectrum(x, y)).spectrum
    np.testing.assert_allclose(selected(detect_peaks(corrected)), [1700, 900], atol=1, rtol=0)
    for center, width, height, area in [(900, 20, .4, 4.), (1700, 60, .1, 3.)]:
        band = measure(corrected, [center - width / 2, center + width / 2])
        assert band["height"] == pytest.approx(height, rel=.05)
        assert band["area"] == pytest.approx(area, rel=.10)


@pytest.mark.parametrize("direction", [1, -1])
def test_physical_integration_with_interpolated_limits(direction):
    x = [1300, 1315, 1330, 1590, 1600, 1610]
    y = [0., .2, 0., 0., .6, 0.]
    s = Spectrum(x[::direction], y[::direction])
    band = measure(s, [1610, 1590], reference=[1300, 1330])
    assert band["height"] == pytest.approx(.6, abs=1e-10)
    assert band["area"] == pytest.approx(6, abs=1e-10)
    assert band["reference"]["area"] == pytest.approx(3, abs=1e-10)
    assert band["height_ratio"] == pytest.approx(3, abs=1e-10)
    assert band["area_ratio"] == pytest.approx(2, abs=1e-10)
    assert integrate(s, [1595, 1605]) == pytest.approx(4.5, abs=1e-10)
    assert integrate(s, [1602, 1605]) == pytest.approx(1.17, abs=1e-10)
    assert band["area_unit"] == "absorbance·cm⁻¹"
    json.dumps(band, allow_nan=False)


def test_missing_ambiguous_and_weak_reference():
    s = Spectrum(np.arange(9.), [0., .01, 0., .3, 0., 0., 0., .5, 0.])
    for region, minimum, reason in [
        ([4, 6], 0, "reference_missing"),
        ([0, 4], 0, "reference_ambiguous"),
        ([0, 2], .01, "reference_too_weak"),
    ]:
        band = measure(s, [6, 8], reference=region, min_reference=minimum)
        assert band["height"] == .5 and band["area"] == .5
        assert band["reason"] == reason and band["status"] == "partial"
        assert band["height_ratio"] is None and band["area_ratio"] is None
    ambiguous = measure(s, [0, 4])
    assert ambiguous["area"] == pytest.approx(.31) and ambiguous["height"] is None
    assert ambiguous["candidate_positions"] == [1., 3.]
    noarea = Spectrum(np.arange(5.), [-1., 1., -1., 1., 0.])
    assert measure(noarea, [2, 4], reference=[0, 2])["area_ratio"] is None


def test_derivative_candidates_do_not_replace_measurement_spectrum():
    x = np.arange(1600., 1801.)
    s = Spectrum(x, .7 * np.exp(-.5 * ((x - 1700) / 8)**2))
    original = measure(s, [1650, 1750])
    d2 = derivative(s, order=2)
    peaks = detect_peaks(d2)
    assert selected(peaks) == [1700]
    assert peaks[0]["polarity"] == "negative" and peaks[0]["height"] is None
    normalize(s, method="minmax")
    assert measure(s, [1650, 1750]) == original
    with pytest.raises(AnalysisError):
        measure(d2, [1650, 1750])


def test_pair_direction_uses_position_not_intensity():
    x = [1690, 1700, 1710, 1720, 1730]
    a = detect_peaks(Spectrum(x, [0, .4, 0, .6, 0]))
    b = detect_peaks(Spectrum(x, [0, .6, 0, .4, 0]))
    rows = compare_peaks(b, a, tolerance=5)
    assert [r["delta_position"] for r in rows] == [0, 0]
    assert [r["delta_height"] for r in rows] == pytest.approx([-.2, .2])
    unconfirmed = compare_peaks(b, a, comparable=False)
    assert all(r["delta_height"] is None and r["delta_position"] == 0 for r in unconfirmed)
    one = detect_peaks(Spectrum(x, [0, 0, 1., 0, 0]))
    tied = compare_peaks(one, a, tolerance=12)
    assert all(r["status"] == "ambiguous" and r["delta_position"] is None for r in tied)
    assert len(tied[0]["candidates"]) == 2
    missing = compare_peaks(one, a, tolerance=5)
    assert all(r["status"] == "unmatched" and r["delta_height"] is None for r in missing)
    json.dumps(rows + tied + missing, allow_nan=False)


def test_disallow_duplicate_match():
    goals = [{"position": 1000, "id": "first"}, {"position": 1004, "id": "second"}]
    rows = compare_peaks(goals, [{"position": 1001, "id": "ref"}])
    assert rows[0]["status"] == "matched" and rows[0]["delta_position"] == -1
    assert rows[1]["status"] == "ambiguous" and rows[1]["reference_id"] is None
    assert rows[1]["candidates"][0]["id"] == "ref"


def test_directed_pair_of_measurements():
    x = np.arange(1300., 1751.)
    measurements = []
    for center, height in [(1700, .4), (1703, .6)]:
        y = triangle(x, center, height, 20.) + triangle(x, 1400, height / 2, 30.)
        band = measure(Spectrum(x, y), [center - 10, center + 10], reference=[1385, 1415])
        assert band["height_ratio"] == pytest.approx(2)
        assert band["area_ratio"] == pytest.approx(4 / 3)
        measurements.append(band)
    for direction in [1, -1]:
        a, b = measurements[::direction]
        match, = compare_peaks([b], [a])
        assert match["delta_position"] == direction * 3
        assert match["delta_height"] == pytest.approx(direction * .2)
        assert match["delta_area"] == pytest.approx(direction * 2.)
        assert match["delta_height_ratio"] == pytest.approx(0, abs=1e-12)
        assert match["delta_area_ratio"] == pytest.approx(0, abs=1e-12)


def test_peak_qc_and_invalid_filters():
    s = Spectrum([1, 2, 3], [1., 1., 1.])
    assert peak_qc(s, detect_peaks(s)) == ["flat_spectrum"]
    for options in [{"limit": 0}, {"min_spacing": -1}, {"prominence": float("inf")},
                    {"region": [0, 4]}, {"polarity": "unknown"}]:
        with pytest.raises(AnalysisError):
            detect_peaks(s, **options)

