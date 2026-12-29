from dataclasses import replace

import numpy as np
import pytest

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.comparison import difference, sample_pairs
from ghostftir.processing import process


def test_pairs():
    names = list("ABCD")
    assert sample_pairs(names, reference="A") == [("B","A"), ("C","A"), ("D","A")]
    assert sample_pairs(names, mode="all") == [
        ("B","A"), ("C","A"), ("D","A"), ("C","B"), ("D","B"), ("D","C")]
    assert sample_pairs(names, mode="sequential") == [("B","A"), ("C","B"), ("D","C")]
    custom = [("C","A"), ("D","B")]
    assert sample_pairs(names, mode="custom", pairs=custom) == custom


@pytest.mark.parametrize("opts", [
    {}, {"mode": "unknown"}, {"mode": "custom", "pairs":[["X","A"]]},
    {"mode":"custom","pairs":[["B","A"],["B","A"]]}, {"mode":"reference","reference":"Z"},
    {"mode":"custom","pairs":[["B","B"]]}, {"mode":"custom","pairs":["BA"]},
])
def test_invalid_pairs(opts):
    with pytest.raises(AnalysisError):
        sample_pairs(list("ABC"), **opts)


def test_signed_arithmetic():
    a = Spectrum([1,2,3],[.4]*3,name="A")
    b = Spectrum([3,2,1],[.6]*3,name="B")
    for one, other, k, expected in [(a,a,1,0), (b,a,1,.2), (a,b,1,-.2),
                                     (b,a,1.25,.1), (a,b,1.25,-.35)]:
        full = difference(one, other, k=k)
        np.testing.assert_allclose(full.y, expected, atol=1e-12, rtol=0)
        window = difference(one, other, k=k, region=[3,2])
        np.testing.assert_array_equal(window.y, full.y[1:])
        assert full.meta["target"] == one.name
        assert full.meta["reference"] == other.name
        assert full.meta["k"] == k
    assert not a.x.flags.writeable and not b.y.flags.writeable


def test_interpolation():
    b = Spectrum([0,1,2,3,4],[.2,1.2,2.2,3.2,4.2])
    a = Spectrum([.5,1.5,2.5,3.5],[.5,1.5,2.5,3.5])
    with pytest.raises(AnalysisError, match="插值"):
        difference(b,a)
    delta = difference(b,a,interpolate=True)
    np.testing.assert_array_equal(delta.x, [1,2,3])
    np.testing.assert_allclose(delta.y, .2, atol=1e-10, rtol=0)
    assert delta.meta["grid"] == "linear_on_target"
    with pytest.raises(AnalysisError):
        difference(b,a,region=[10,11],interpolate=True)


def test_compatibility():
    s = Spectrum([1,2,3], [1,2,1], meta={"resolution_cm1":4})
    for other in (replace(s,kind="percent"), replace(s,meta={"resolution_cm1":2}),
                  s.derive(s.y,op="smooth",params={})):
        with pytest.raises(AnalysisError):
            difference(s, other)
    with pytest.raises(AnalysisError):
        difference(s,s,k=np.nan)
    opts = [{"op":"normalize","method":"l2"}]
    delta = difference(process(s, opts).spectrum, process(replace(s,y=s.y*8),opts).spectrum)
    np.testing.assert_allclose(delta.y,0)


@pytest.mark.parametrize("x,y", [
    ([1,1],[0,1]), ([1,3,2],[1,2,3]), ([],[]), ([0,1],[0,np.nan]),
    ([1],[1,2]), ([np.inf],[.5]), ([1],[[1]])
])
def test_invalid_spectrum(x,y):
    with pytest.raises(AnalysisError):
        Spectrum(x,y)
