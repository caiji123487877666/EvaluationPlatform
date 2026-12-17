"""聚合口径测试：报告与门禁共用 aggregate_per_sample，这些用例即「两边分数一致」的契约。

ResultRow = (sample_id, run_index, grader_id, grader_type, score, passed, error)
"""
from app.aggregation import aggregate_per_sample, per_grader_run_variance


def row(sid, run, gid, gtype="similarity", score=1.0, passed=True, error=""):
    return (sid, run, gid, gtype, score, passed, error)


def test_weighted_average_uses_weights():
    rows = [row("s1", 0, "g1", score=1.0), row("s1", 0, "g2", score=0.0)]
    # g1 权重 3，g2 权重 1 → (1*3 + 0*1) / 4 = 0.75
    out = aggregate_per_sample(rows, {"g1": 3.0, "g2": 1.0})
    assert abs(out["s1"] - 0.75) < 1e-9


def test_rule_veto_zeroes_run():
    rows = [
        row("s1", 0, "rule1", gtype="rule", score=0.0, passed=False),
        row("s1", 0, "g1", score=1.0),
    ]
    out = aggregate_per_sample(rows, {})
    assert out["s1"] == 0.0  # 一票否决记 0，质量分不参与


def test_rule_pass_without_quality_scores_full():
    rows = [row("s1", 0, "rule1", gtype="rule", score=1.0, passed=True)]
    out = aggregate_per_sample(rows, {})
    assert out["s1"] == 1.0


def test_grader_error_excluded_from_mean():
    rows = [
        row("s1", 0, "g1", score=1.0),
        row("s1", 0, "g2", score=0.0, error="judge 输出解析失败"),  # 不计入
    ]
    out = aggregate_per_sample(rows, {"g1": 1.0, "g2": 1.0})
    assert out["s1"] == 1.0  # 等权下若计入 error 行会是 0.5


def test_failed_run_scores_zero():
    rows = [row("s1", 0, "g1", score=1.0)]
    out = aggregate_per_sample(rows, {}, failed_runs=[("s1", 1)])
    assert abs(out["s1"] - 0.5) < 1e-9  # 两轮均值 (1 + 0) / 2


def test_multi_run_averaged_per_sample():
    rows = [row("s1", 0, "g1", score=1.0), row("s1", 1, "g1", score=0.0)]
    out = aggregate_per_sample(rows, {})
    assert abs(out["s1"] - 0.5) < 1e-9


def test_variance_is_per_grader_per_sample():
    rows = [
        # 同一评分器同一概率本跨 run 波动 0.4 → 极差 0.4
        row("s1", 0, "g1", score=0.2), row("s1", 1, "g1", score=0.6),
        # 规则分 0/1 不参与方差分析
        row("s1", 0, "r1", gtype="rule", score=1.0), row("s1", 1, "r1", gtype="rule", score=0.0, passed=False),
    ]
    out = per_grader_run_variance(rows)
    assert "r1" not in out
    assert abs(out["g1"][0] - 0.4) < 1e-9
