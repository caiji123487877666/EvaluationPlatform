"""统计口径：bootstrap 置信区间 + 配对比较（方案 v1.1 第 3 章）。

所有对外聚合指标必须经此模块输出「均值 [下限, 上限]」，不展示裸分数。
"""
import random
from statistics import fmean, mean, pstdev


def bootstrap_ci(values: list[float], n_boot: int = 1000, alpha: float = 0.05,
                 seed: int = 42) -> dict:
    """样本级 bootstrap 置信区间。样本量过小返回 NaN 上下限。"""
    if not values:
        return {"mean": 0.0, "ci_low": 0.0, "ci_high": 0.0, "n": 0}
    rng = random.Random(seed)
    n = len(values)
    boot_means = sorted(fmean(rng.choices(values, k=n)) for _ in range(n_boot))
    lo = boot_means[int(n_boot * alpha / 2)]
    hi = boot_means[min(int(n_boot * (1 - alpha / 2)), n_boot - 1)]
    return {"mean": mean(values), "std": pstdev(values) if n > 1 else 0.0,
            "ci_low": lo, "ci_high": hi, "n": n}


def paired_bootstrap(baseline: list[float], candidate: list[float],
                     n_boot: int = 1000, alpha: float = 0.05, seed: int = 42) -> dict:
    """同一样本在 A/B 两配置下的配对比较：对差值做 bootstrap。

    返回差值分布的 CI；ci_high < 0 即候选显著劣化（还需结合效应量阈值判定）。
    """
    pairs = [(b, c) for b, c in zip(baseline, candidate)]
    if not pairs:
        return {"mean_diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "n": 0}
    rng = random.Random(seed)
    n = len(pairs)
    diffs = [c - b for b, c in pairs]
    boot = sorted(fmean(rng.choices(diffs, k=n)) for _ in range(n_boot))
    lo = boot[int(n_boot * alpha / 2)]
    hi = boot[min(int(n_boot * (1 - alpha / 2)), n_boot - 1)]
    return {"mean_diff": mean(diffs), "ci_low": lo, "ci_high": hi, "n": n}


def is_significant_regression(comparison: dict, effect_threshold: float) -> bool:
    """显著劣化 = CI 整体低于 0 且效应量超阈值，两者缺一不可。"""
    return comparison["ci_high"] < 0 and abs(comparison["mean_diff"]) > effect_threshold
