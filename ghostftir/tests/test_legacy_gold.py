"""M2.6 — 按 Foveliem 的 15 项合成规约重建，不读取任何实验数据或仓库文件。

来源 miaodongli/WarmWinter-Foveliem @ 82fe0983211d8c1f8482111bf709b13ff5bac874
Domains/Research/Products/ResearchOS/tests/fixtures/ftir_gold_set/manifest.json
测试参数与 SHA-256 均取自该清单。测试用旧格式八位小数序列化后再读回，
同时验证源字节和原判据。行为变更及替代判据见 docs/algorithms.md。
"""
import builtins
import hashlib
import io

import numpy as np
import pytest

from ghostftir.core import AnalysisError, Spectrum
from ghostftir.peaks import detect_peaks, peak_qc
from ghostftir.processing import process


DIGESTS = {
    "clean-single-peak": "a88e3261bb7abb066ff1295e8aaf4fbed88e7a5cd4943039591a18c9cdcd36d4",
    "multiple-peaks": "71169c45f79ca49524b4591cca395d634ea928133763c018ff0eec2b734daee9",
    "baseline-drift": "f47a31ab9c104ae10b00a9fc82eaa732870a1b0e7de3e8051c6a0d72a333bbb7",
    "adjacent-peaks-physical-spacing": "149190b3d3b4eb8960b7f6b93c08f2975e5dec638b476dfa719d4d97f3e35f7e",
    "irregular-sampling": "3ee4d7599df8d63f6377b93e0f06363c4af710492864d4e48939ae3ef505887f",
    "flat-spectrum": "b7e265018b4026a7b6e813a62ffad8f047f77c03912e9b8aa8fd849453197239",
    "no-peak-spectrum": "151a72e3bb79540c75a0bd34ed9c7abd29de6a8651e15289e06cbadcc3381c03",
    "invalid-axis": "945f353f20e01a38eff4cef8baf0f77c581477641aac6b07c6d4c55c0b724ae2",
    "absorbance-input": "bb45743eee40ea793f7879c8ecca8e2817d3849c41c74c4353ec1420009f10a0",
    "transmittance-fraction-input": "036705d4c4e22ed06f3309041512972ba882ebf44fb37dec42dde38aa4bf264b",
    "transmittance-percent-input": "b490fc9560a0b98b02d9c37bd7f4cfc8a3a9d295e8b45b4db97b62b16e812fee",
    "low-dynamic-range-transmittance-percent": "ba267e5720eaa5e0bd555ea66ac65def525cb8c24b19d7697e6fcbb4a93823a8",
    "region-boundaries": "bca0fb58e0791fa95c49a2fdac0b304b1c549ec860d0e5666522149b73797bb4",
    "equal-prominence-tie": "05699cd60cbe2ec979a40a9b54360b02654e60f6e4a9933fd75ff97d499e4680",
}

CASES = {
    # 基线截距，(中心，振幅，高斯标准差)，预期位置。原测试只规定数量的情况额外核对位置。
    "clean-single-peak": (.1, [(1650, 2, 30)], [1650]),
    "multiple-peaks": (.1, [(1100, 1.5, 25), (1650, 1.8, 30), (2920, 1.4, 35)], [1100, 1650, 2920]),
    "baseline-drift": (.2, [(1650, 2, 30)], [1650]),
    "adjacent-peaks-physical-spacing": (0, [(1600, 1.5, 18), (1630, 1.4, 18)], []),
    "irregular-sampling": (.1, [(1650, 1.8, 24)], [1650]),
    "flat-spectrum": (0, [], []),
    "no-peak-spectrum": (.1, [(1650, .01, 30)], []),
    "absorbance-input": (.1, [(1650, 1.5, 30)], [1650]),
    "transmittance-fraction-input": (.1, [(1650, 1.5, 30)], [1650]),
    "transmittance-percent-input": (.1, [(1650, 1.5, 30)], [1650]),
    "low-dynamic-range-transmittance-percent": (.12, [(1650, .32, 30)], [1650]),
    "region-boundaries": (.1, [(1550, 1.5, 22), (2050, 1.5, 22), (3050, 1.5, 22)],
                          [1550, 2050, 3050]),
    "equal-prominence-tie": (0, [(1600, 1.5, 18), (1700, 1.5, 18)], [1600, 1700]),
}


def _legacy_spectrum(case):
    if case == "invalid-axis":
        raw = b"1000,0.1\n1020,0.2\n1010,0.3\n"
        kind = "absorbance"
    else:
        baseline, peaks, _ = CASES[case]
        if case == "irregular-sampling":
            x = np.array([1400, 1410, 1430, 1440, 1470, 1490, 1520, 1550, 1570, 1600, 1620,
                          1650, 1670, 1700, 1730, 1760, 1790, 1820, 1850, 1880, 1900], dtype=float)
        elif case in {"adjacent-peaks-physical-spacing", "equal-prominence-tie"}:
            x = np.arange(1400., 1901., 10.)
        else:
            x = np.arange(400., 4001., 10.)
        y = np.full_like(x, baseline)
        if case == "baseline-drift":
            y += .00008 * (x - x[0])
        for center, amplitude, sigma in peaks:
            y += amplitude * np.exp(-.5 * ((x - center) / sigma) ** 2)
        kind = "absorbance"
        if "transmittance" in case:
            kind = "percent" if "percent" in case else "transmittance"
            y = 10.**(-y) * (100 if kind == "percent" else 1)
        raw = "".join(f"{xi:.8f},{yi:.8f}\n" for xi, yi in zip(x, y, strict=True)).encode("ascii")
    assert hashlib.sha256(raw).hexdigest() == DIGESTS[case]
    x, y = np.loadtxt(io.BytesIO(raw), delimiter=",", unpack=True)
    return Spectrum(x, y, kind=kind)


@pytest.mark.parametrize("case", list(CASES))
def test_legacy_synthetic_cases(case):
    source = _legacy_spectrum(case)
    steps = [{"op": "absorbance"}, {"op": "asls"}]
    if case == "irregular-sampling":
        # 旧实现默认按索引平滑。新版要求显式确认网格，额外对照重采样后峰位。
        with pytest.raises(AnalysisError) as err:
            process(source, steps)
        assert err.value.code == "irregular_spacing"
        steps.insert(1, {"op": "resample", "step": 10})
    result = process(source, steps)
    assert result.diagnostics[0]["converged"]
    rows = detect_peaks(result.spectrum, min_spacing=50)
    positions = [row["position"] for row in rows if row["selected"]]
    expected = CASES[case][2]
    if case == "adjacent-peaks-physical-spacing":
        assert len(positions) <= 1
    elif case in {"flat-spectrum", "no-peak-spectrum"}:
        assert positions == []
        assert peak_qc(result.spectrum, rows)[0] in {"flat_spectrum", "no_peaks_detected"}
    else:
        assert len(positions) >= len(expected)
        for center in expected:
            assert min(abs(center - x) for x in positions) <= 10.
    if case == "equal-prominence-tie":
        assert rows == detect_peaks(process(source, steps).spectrum, min_spacing=50)


def test_invalid_axis():
    with pytest.raises(AnalysisError) as err:
        _legacy_spectrum("invalid-axis")
    # 新核心统一命名，仍在构建光谱时拒绝，不会重排或删行。
    assert err.value.code == "invalid_axis"


def test_knowledge_unavailable_core_unchanged(monkeypatch):
    # 首版没有知识增强，验证即便知识库无法导入，数值和处理记录也保持一致。
    def compute():
        s = _legacy_spectrum("clean-single-peak")
        result = process(s, [{"op": "absorbance"}, {"op": "asls"}])
        return result.spectrum, detect_peaks(result.spectrum)

    before, expected = compute()
    original_import = builtins.__import__

    def block_knowledge(name, *args, **kwargs):
        if "knowledge" in name:
            raise ImportError("测试中不提供知识库")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", block_knowledge)
    after, actual = compute()
    assert expected == actual and before.history == after.history
    np.testing.assert_array_equal(before.x, after.x)
    np.testing.assert_array_equal(before.y, after.y)



# 旧版 14 份不同输入中，乱序谱不能构建，非等距谱需要改动网格。
# 只对剩下 12 份相同输入做逐点等价性断言，不对重采样后的谱声称同输入。
UNIFORM_CASES = [case for case in CASES if case != "irregular-sampling"]


def _foveliem_reference(source):
    """按旧版 intensity.py、baseline.py 的公式及显式参数独立调用原依赖。"""
    from pybaselines.whittaker import asls

    raw = np.array(source.y, dtype=np.float64, copy=True)
    if source.kind == "absorbance":
        absorbance = raw
    else:
        assert source.kind in {"transmittance", "percent"}
        fraction = raw if source.kind == "transmittance" else raw / 100.
        assert np.all(fraction > 0)
        absorbance = -np.log10(fraction)
    baseline, diagnostics = asls(
        absorbance.copy(), lam=1e6, p=.01, diff_order=2, max_iter=50, tol=.001,
        x_data=source.x,
    )
    return absorbance, baseline, absorbance - baseline, diagnostics


@pytest.mark.parametrize("case", UNIFORM_CASES)
def test_pointwise_legacy_asls_on_identical_input(case):
    import pybaselines

    source = _legacy_spectrum(case)
    assert np.all(np.diff(source.x) == 10)
    absorbance, baseline, corrected, diag = _foveliem_reference(source)
    actual = process(source, [{"op": "absorbance"}, {"op": "asls"}])
    for stage, expected, tolerance in (
        (actual.stages[0], absorbance, 1e-12),
        (actual.baselines[0], baseline, 1e-10),
        (actual.spectrum, corrected, 1e-10),
    ):
        np.testing.assert_array_equal(stage.x, source.x)
        assert stage.kind == "absorbance"
        np.testing.assert_allclose(stage.y, expected, rtol=0, atol=tolerance, equal_nan=False)
    history = diag["tol_history"]
    assert np.isfinite(history).all() and history.size > 0
    observed = actual.diagnostics[0]
    assert observed["pybaselines"] == pybaselines.__version__ == "1.2.1"
    assert observed["converged"] is bool(history[-1] <= .001)
    assert observed["iterations"] == history.size
    assert observed["final_tolerance"] == pytest.approx(history[-1], abs=1e-12, rel=0)
    np.testing.assert_allclose(observed["tol_history"], history, rtol=0, atol=1e-12)
    np.testing.assert_array_equal(observed["weights"], diag["weights"])
