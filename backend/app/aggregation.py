"""统一聚合逻辑：报告（aggregate_task）与门禁（baseline check / compare）共用。

规则（rule 类型）一票否决记 0；质量分按 TaskGrader.weight 加权平均；
评分器执行出错（error 非空）的结果不计入任何均值。

一轮里如果：
  - 有规则评分器且全部通过，但所有质量评分器都出错了 → 该轮跳过（不算进均值，缺失率++）
  - 无规则评分器且所有质量评分器都出错了 → 同样跳过

这样"评分器错误不计入"的口径才对。
"""
from collections import defaultdict

# 结果行: (sample_id, run_index, grader_id, grader_type, score, passed, error)
ResultRow = tuple[str, int, str, str, float, bool, str]


def aggregate_per_sample(rows: list[ResultRow],
                         weights: dict[str, float],
                         failed_runs: list[tuple[str, int]] | None = None
                         ) -> tuple[dict[str, float], dict[str, int]]:
    """返回 ({sample_id: 样本总分}, {sample_id: 缺失轮次计数})。

    一轮的处理：
      1. 有效规则评分器（非 error）有未通过 → 一票否决，该轮记 0
      2. 否则，有任何有效质量评分器 → 加权平均
      3. 否则 → 跳过该轮（缺失）
    另外：failed_runs 里的推理失败轮次固定记 0。
    """
    per_run: dict[tuple[str, int], list[ResultRow]] = defaultdict(list)
    for row in rows:
        per_run[(row[0], row[1])].append(row)

    per_sample: dict[str, list[float]] = defaultdict(list)
    missing: dict[str, int] = defaultdict(int)

    # 推理失败轮次固定 0 分
    for sid, run in failed_runs or []:
        per_sample[sid].append(0.0)

    for (sample_id, _run), run_rows in per_run.items():
        valid = [r for r in run_rows if not r[6]]  # 排除评分错误
        rule_rows = [r for r in valid if r[3] == "rule"]
        quality_rows = [r for r in valid if r[3] != "rule"]

        if rule_rows and any(not r[5] for r in rule_rows):
            # 1. 一票否决
            per_sample[sample_id].append(0.0)
        elif quality_rows:
            # 2. 有效质量分 → 加权平均（规则分如果全过则不参与，规则分 = 0/1 类型的硬门槛）
            total_w = sum(weights.get(r[2], 1.0) for r in quality_rows)
            weighted = sum(r[4] * weights.get(r[2], 1.0) for r in quality_rows)
            per_sample[sample_id].append(weighted / total_w if total_w else 0.0)
        else:
            # 3. 无有效质量分（要么规则通过但全 Judge error，要么根本没质量评分器）→ 缺失
            missing[sample_id] += 1
            # 不 append，让这轮跳过计算

    return ({sid: sum(scores) / len(scores)
             for sid, scores in per_sample.items() if scores},
            dict(missing))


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
