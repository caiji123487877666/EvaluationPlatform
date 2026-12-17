"""统计口径测试：bootstrap CI / 配对比较 / 显著劣化判定。"""
from app.stats import bootstrap_ci, is_significant_regression, paired_bootstrap


def test_bootstrap_ci_empty():
    out = bootstrap_ci([])
    assert out["n"] == 0 and out["mean"] == 0.0


def test_bootstrap_ci_constant_values():
    out = bootstrap_ci([0.8] * 50)
    assert out["mean"] == 0.8
    assert out["ci_low"] == out["ci_high"] == 0.8  # 无波动时 CI 收敛到点值


def test_bootstrap_ci_deterministic():
    vals = [0.1 * i for i in range(30)]
    assert bootstrap_ci(vals) == bootstrap_ci(vals)  # 固定种子，结果可复现


def test_bootstrap_ci_bounds_order():
    vals = [0.2, 0.4, 0.6, 0.8] * 10
    out = bootstrap_ci(vals)
    assert out["ci_low"] <= out["mean"] <= out["ci_high"]


def test_paired_bootstrap_detects_regression():
    base = [0.9] * 40
    cand = [0.7] * 40
    comp = paired_bootstrap(base, cand)
    assert abs(comp["mean_diff"] + 0.2) < 1e-9
    assert comp["ci_high"] < 0
    assert is_significant_regression(comp, effect_threshold=0.03)


def test_small_effect_below_threshold_not_regression():
    base = [0.9] * 40
    cand = [0.89] * 40  # 差 0.01 < 阈值 0.03
    comp = paired_bootstrap(base, cand)
    assert not is_significant_regression(comp, effect_threshold=0.03)


def test_noisy_diff_within_ci_not_regression():
    # 差值围绕 0 波动：CI 覆盖 0，不判劣化
    base = [0.5, 0.9] * 20
    cand = [0.9, 0.5] * 20
    comp = paired_bootstrap(base, cand)
    assert comp["ci_high"] > 0
    assert not is_significant_regression(comp, effect_threshold=0.03)
