"""统一聚合逻辑：报告（aggregate_task）与门禁（baseline check / compare）共用。

规则（rule 类型）一票否决记 0；质量分按 TaskGrader.weight 加权平均；
评分器执行出错（error 非空）的结果不计入任何均值。
"""
from collections import defaultdict

# 结果行: (sample_id, run_index, grader_id, grader_type, score, passed, error)
ResultRow = tuple[str, int, str, str, float, bool, str]


def aggregate_per_sample(rows: list[ResultRow],
                         weights: dict[str, float],
                         failed_runs: list[tuple[str, int]] | None = None) -> dict[str, float]:
    """聚合为 {sample_id: 样本总分}（跨 run_index 先算单轮加权分，再取多轮均值）。

    - 该轮任一规则评分器 passed=False → 该轮记 0（一票否决）；
    - error 非空的评分结果（如 Judge 解析失败）不计入；
    - 质量分按 weights[grader_id] 加权；无权重时等权；
    - failed_runs 中推理失败的 (sample_id, run_index) 记 0 分，不悄悄丢弃。
    """
    per_run: dict[tuple[str, int], list[ResultRow]] = defaultdict(list)
    for row in rows:
        per_run[(row[0], row[1])].append(row)

    per_sample: dict[str, list[float]] = defaultdict(list)
    for sample_id, run_index in failed_runs or []:
        per_sample[sample_id].append(0.0)  # 推理失败记 0，避免结论偏乐观
    for (sample_id, _run), run_rows in per_run.items():
        valid = [r for r in run_rows if not r[6]]  # 排除评分错误
        rule_rows = [r for r in valid if r[3] == "rule"]
        quality_rows = [r for r in valid if r[3] != "rule"]
        if any(not r[5] for r in rule_rows):
            per_sample[sample_id].append(0.0)  # 一票否决
            continue
        if not quality_rows:
            per_sample[sample_id].append(1.0 if rule_rows else 0.0)
            continue
        total_w = sum(weights.get(r[2], 1.0) for r in quality_rows)
        weighted = sum(r[4] * weights.get(r[2], 1.0) for r in quality_rows)
        per_sample[sample_id].append(weighted / total_w if total_w else 0.0)

    return {sid: sum(scores) / len(scores) for sid, scores in per_sample.items()}


def per_grader_run_variance(rows: list[ResultRow]) -> dict[str, list[float]]:
    """同一 (评分器, 样本) 在多次 run 间的分数列表，供高方差分析。

    规则分（0/1）天然两极，方差分析只对非规则评分器有意义。
    """
    series: dict[tuple[str, str], list[float]] = defaultdict(list)
    for sample_id, _run, grader_id, gtype, score, _passed, error in rows:
        if error or gtype == "rule":
            continue
        series[(grader_id, sample_id)].append(score)
    out: dict[str, list[float]] = defaultdict(list)
    for (grader_id, sample_id), scores in series.items():
        out[grader_id].append(max(scores) - min(scores) if len(scores) > 1 else 0.0)
    return out
