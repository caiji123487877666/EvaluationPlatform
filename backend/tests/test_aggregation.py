"""聚合口径测试：报告与门禁共用 aggregate_per_sample，这些用例即「两边分数一致」的契约。

ResultRow = (sample_id, run_index, grader_id, grader_type, score, passed, error)
"""
from app.aggregation import aggregate_per_sample, per_grader_run_variance


def row(sid, run, gid, gtype="similarity", score=1.0, passed=True, error=""):
    return (sid, run, gid, gtype, score, passed, error)


def test_weighted_average_uses_weights():
    rows = [row("s1", 0, "g1", score=1.0), row("s1", 0, "g2", score=0.0)]
    out, missing = aggregate_per_sample(rows, {"g1": 3.0, "g2": 1.0})
    assert abs(out["s1"] - 0.75) < 1e-9
    assert missing == {}


def test_rule_veto_zeroes_run():
    rows = [
        row("s1", 0, "rule1", gtype="rule", score=0.0, passed=False),
        row("s1", 0, "g1", score=1.0),
    ]
    out, _ = aggregate_per_sample(rows, {})
    assert out["s1"] == 0.0  # 一票否决记 0，质量分不参与


def test_rule_only_task_pass_scores_full():
    """纯规则任务（没有配置质量评分器）：规则全过记 1.0，不能算缺失。"""
    rows = [row("s1", 0, "rule1", gtype="rule", score=1.0, passed=True)]
    out, missing = aggregate_per_sample(rows, {}, has_quality_graders=False)
    assert out["s1"] == 1.0
    assert missing == {}


def test_rule_only_task_veto_scores_zero():
    rows = [row("s1", 0, "rule1", gtype="rule", score=0.0, passed=False)]
    out, _ = aggregate_per_sample(rows, {}, has_quality_graders=False)
    assert out["s1"] == 0.0


def test_rule_only_task_rule_error_is_missing():
    """规则评分器自身出错（没有有效结果）→ 缺失，而不是 1.0。"""
    rows = [row("s1", 0, "rule1", gtype="rule", score=0.0, passed=False, error="boom")]
    out, missing = aggregate_per_sample(rows, {}, has_quality_graders=False)
    assert "s1" not in out and missing == {"s1": 1}


def test_grader_error_excluded_from_mean_when_other_valid():
    # 还有一个正常评分器 → 只算那个（跳过 error 的）
    rows = [
        row("s1", 0, "g1", score=1.0),
        row("s1", 0, "g2", score=0.0, error="judge 输出解析失败"),
    ]
    out, _ = aggregate_per_sample(rows, {"g1": 1.0, "g2": 1.0})
    assert out["s1"] == 1.0  # 只算 g1


def test_failed_run_scores_zero():
    rows = [row("s1", 0, "g1", score=1.0)]
    out, _ = aggregate_per_sample(rows, {}, failed_runs=[("s1", 1)])
    assert abs(out["s1"] - 0.5) < 1e-9  # 两轮均值 (1 + 0) / 2


def test_multi_run_averaged_per_sample():
    rows = [row("s1", 0, "g1", score=1.0), row("s1", 1, "g1", score=0.0)]
    out, _ = aggregate_per_sample(rows, {})
    assert abs(out["s1"] - 0.5) < 1e-9


def test_variance_is_per_grader_per_sample():
    rows = [
        row("s1", 0, "g1", score=0.2), row("s1", 1, "g1", score=0.6),
        row("s1", 0, "r1", gtype="rule", score=1.0),
    ]
    out = per_grader_run_variance(rows)
    assert "r1" not in out
    assert abs(out["g1"][0] - 0.4) < 1e-9


# ===== 以下是修复前会算错分数的口径 bug =====

def test_judge_error_only_grader_round_missing():
    """关键：一轮里只有 Judge 评分器且 Judge 出错 → 该轮缺失，不记 0 也不记 1。"""
    rows = [row("s1", 0, "j1", score=0.0, error="judge 挂了")]
    out, missing = aggregate_per_sample(rows, {})
    assert out == {}  # s1 的所有轮次都缺失
    assert missing == {"s1": 1}


def test_rule_pass_but_judge_error_round_missing():
    """规则全过但 Judge 全错 → 该轮缺失，不应该记 1.0 满分。"""
    rows = [
        row("s1", 0, "r1", gtype="rule", score=1.0, passed=True),
        row("s1", 0, "j1", score=0.0, error="judge 挂了"),
    ]
    out, missing = aggregate_per_sample(rows, {}, has_quality_graders=True)
    assert "s1" not in out  # 配置了 Judge 但 Judge 出错 → 该轮缺失，不能记 1.0
    assert missing == {"s1": 1}


def test_rule_veto_still_zeroes_when_judge_error():
    """规则否决优先，即使 Judge 也错 → 该轮记 0。"""
    rows = [
        row("s1", 0, "r1", gtype="rule", score=0.0, passed=False),
        row("s1", 0, "j1", score=0.0, error="judge 挂了"),
    ]
    out, _ = aggregate_per_sample(rows, {})
    assert out["s1"] == 0.0  # 规则否决优先于 Judge 缺失
