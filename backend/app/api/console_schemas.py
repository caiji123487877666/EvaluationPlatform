"""控制台接口的响应模型。

前端用 openapi-typescript 从 /openapi.json 生成类型（frontend/src/api/schema.d.ts），
这里改字段后需要在 frontend 目录执行 `npm run gen:api` 同步，前端编译会提示所有受影响的地方。
"""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

TaskStatus = Literal["pending", "running", "paused", "done", "failed", "cancelled"]
TaskPhase = Literal["generate", "score", "aggregate", "done"]
SampleFlag = Literal["veto", "grader_error", "gen_failed", "missing", "high_variance"]


class CI(BaseModel):
    mean: float
    ci_low: float
    ci_high: float
    n: int
    std: float | None = None


class GraderRef(BaseModel):
    id: str
    name: str
    type: Literal["rule", "similarity", "judge"]
    version: int
    weight: float


class TaskView(BaseModel):
    id: str
    name: str
    status: TaskStatus
    phase: TaskPhase
    tier: Literal["smoke", "full"]
    progress: float
    cost_stats: dict[str, Any]
    error: str
    dataset_version_id: str
    endpoint_id: str
    dataset_version: int | None = None
    model: str | None = None
    endpoint_name: str | None = None
    n_runs: int
    generation_source_id: str | None = None
    graders: list[GraderRef]
    overall: CI | None = None
    gate_baseline_id: str | None = None  # 完成后自动门禁的基线
    created_at: str | None = None
    finished_at: str | None = None


class TaskDetail(TaskView):
    config_snapshot: dict[str, Any]


class TaskList(BaseModel):
    items: list[TaskView]
    next_cursor: str | None


class Metrics(BaseModel):
    """worker.aggregate_task 写入 Report.metrics 的结构。"""
    model_config = ConfigDict(extra="allow")

    overall: CI
    by_grader: dict[str, CI]
    rule_veto_count: int
    grader_errors: int
    generation_failures: int
    missing_runs: int = 0
    missing_per_sample: dict[str, int] = {}
    high_variance: dict[str, dict[str, float]] = {}
    cost_stats: dict[str, Any] = {}


class HistogramBin(BaseModel):
    lo: float
    hi: float
    count: int


class EndpointRef(BaseModel):
    id: str | None = None
    name: str | None = None
    model: str | None = None
    params: dict[str, Any] | None = None


class SnapshotSummary(BaseModel):
    dataset_id: str | None = None
    dataset_version: int | None = None
    tier: Literal["smoke", "full"] | None = None
    n_runs: int | None = None
    endpoint: EndpointRef
    judge_endpoint: EndpointRef | None = None
    budget_tokens: int | None = None
    created_at: str | None = None


class ReportView(BaseModel):
    task_id: str
    status: TaskStatus
    metrics: Metrics | None
    generated_at: str | None
    histogram: list[HistogramBin] | None
    flag_counts: dict[SampleFlag, int] | None = None  # 每种问题标记涉及的样本数
    rate_limited_runs: int
    graders: list[GraderRef]
    snapshot: SnapshotSummary
    holdout: bool


class Counter(BaseModel):
    done: int
    total: int


class ProgressView(BaseModel):
    task_id: str
    status: TaskStatus
    phase: TaskPhase
    generation: Counter
    scoring: Counter


class SampleRow(BaseModel):
    sample_id: str
    score: float | None
    runs: int
    grader_scores: dict[str, float]
    flags: list[SampleFlag]
    preview: str | None = None


class SampleList(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[SampleRow]
    graders: list[GraderRef]
    flag_counts: dict[SampleFlag, int]
    holdout: bool


class GradeView(BaseModel):
    grader_id: str
    grader_name: str
    grader_type: str
    grader_version: int
    score: float
    passed: bool
    error: str | None
    detail: dict[str, Any]


class RunView(BaseModel):
    run_index: int
    output: str | None
    generation_error: str | None
    tokens_used: int
    latency_ms: float
    system_fingerprint: str | None
    served_model_version: str | None
    results: list[GradeView]


class SampleDetail(BaseModel):
    sample_id: str
    score: float | None
    holdout: bool
    input: dict[str, Any] | None
    reference: dict[str, Any] | None
    tags: dict[str, Any]
    runs: list[RunView]


# ---------------- 多任务对比 ----------------

class PairedDiff(BaseModel):
    """与锚点的配对差值（本任务 − 锚点）及 95% 置信区间。"""
    mean_diff: float
    ci_low: float
    ci_high: float
    n: int
    verdict: Literal["better", "worse", "inconclusive"]  # 区间不含 0 才算有差异


class CompareEntry(CI):
    task_id: str
    name: str
    endpoint_id: str
    model: str | None = None
    tier: Literal["smoke", "full"]
    n_runs: int
    scored_samples: int  # 该任务自身有分数的样本数；n 是参与对比的共同样本数
    vs_anchor: PairedDiff | None = None  # 锚点自身、或没有共同样本时为 null


class CompareView(BaseModel):
    anchor_task_id: str
    paired_samples: int
    dataset_version_id: str
    dataset_version: int | None = None
    holdout: bool
    series: list[CompareEntry]


class CompareSample(BaseModel):
    sample_id: str
    delta: float
    delta_task_id: str
    scores: dict[str, float]
    preview: str | None = None


class CompareSampleList(BaseModel):
    total: int
    items: list[CompareSample]
    holdout: bool


# ---------------- 基线与门禁 ----------------

class TaskBrief(BaseModel):
    id: str
    name: str
    model: str | None = None
    tier: Literal["smoke", "full"]
    dataset_version_id: str
    dataset_version: int | None = None
    overall: CI | None = None


class Proposal(BaseModel):
    task_id: str
    task: TaskBrief | None = None
    proposer: str
    reason: str = ""
    proposed_at: str


class ApprovalRecord(Proposal):
    from_task_id: str | None = None
    from_task: TaskBrief | None = None
    outcome: Literal["approved", "rejected", "withdrawn"]
    reviewer: str  # 做出决定的人；撤回时就是提案人自己
    decided_at: str | None = None


class GateComparison(BaseModel):
    mean_diff: float
    ci_low: float
    ci_high: float
    n: int


class GateEvidence(BaseModel):
    sample_id: str
    delta: float
    baseline: float
    candidate: float


class GateCheck(BaseModel):
    """一次门禁检查。字段 pass 是 CLI / CI 依赖的对外契约。"""
    model_config = ConfigDict(populate_by_name=True)

    id: str
    baseline_id: str
    baseline_task_id: str  # 检查当时的基线任务；基线更换后历史记录不变
    baseline_task: TaskBrief | None = None
    candidate_task_id: str
    candidate_task: TaskBrief | None = None
    passed: bool = Field(alias="pass")
    tier: Literal["smoke", "full"]
    comparison: GateComparison
    effect_threshold: float
    verdict: str
    evidence_top_badcases: list[GateEvidence]
    triggered_by: str
    created_at: str


class GateCheckList(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[GateCheck]


class BaselineView(BaseModel):
    id: str
    name: str
    task_id: str
    task_name: str
    task: TaskBrief | None = None
    dataset_version_id: str | None = None
    tier: Literal["smoke", "full"] | None = None
    effect_threshold: float
    pending: Proposal | None = None
    history: list[ApprovalRecord]
    last_check: GateCheck | None = None  # 针对当前基线任务的最近一次检查
    created_at: str | None = None


class BaselineList(BaseModel):
    items: list[BaselineView]


class BaselineCreated(BaseModel):
    id: str
    name: str


# ---------------- 按标签切片 ----------------

class TagKey(BaseModel):
    key: str
    tagged_samples: int
    n_values: int


class SliceView(CI):
    value: str | None  # null 表示没有这个标签的样本


class TaskSlices(BaseModel):
    tags: list[TagKey]
    tag: str | None
    slices: list[SliceView]
    omitted_values: int  # 取值太多时省略掉的组数


class CompareSlice(BaseModel):
    value: str | None
    n: int
    anchor: CI
    other: CI
    diff: PairedDiff


class CompareSlices(BaseModel):
    tags: list[TagKey]
    tag: str | None
    anchor_task_id: str
    vs_task_id: str
    slices: list[CompareSlice]
    omitted_values: int


# ---------------- 新建任务用的选项列表 ----------------

class DatasetItem(BaseModel):
    id: str
    name: str
    type: str
    is_holdout: bool


class DatasetList(BaseModel):
    items: list[DatasetItem]


class VersionItem(BaseModel):
    id: str
    version: int
    sample_count: int
    commit_msg: str
    snapshot_uri: str
    created_at: str | None = None


class VersionList(BaseModel):
    items: list[VersionItem]


class EndpointItem(BaseModel):
    id: str
    name: str
    model: str
    base_url: str
    rpm_limit: int
    has_key: bool


class EndpointList(BaseModel):
    items: list[EndpointItem]


class GraderItem(BaseModel):
    id: str
    name: str
    type: Literal["rule", "similarity", "judge"]
    version: int
    config: dict[str, Any]


class GraderList(BaseModel):
    items: list[GraderItem]


class TierInfo(BaseModel):
    smoke_sample_size: int


class AutoGateView(BaseModel):
    """任务完成后自动门禁的执行状态。pending：等任务完成；running：检查中；
    done：已出结论（见 check）；skipped：没能比较（见 reason）。"""
    status: Literal["pending", "running", "done", "skipped"]
    baseline_id: str
    baseline_name: str | None = None
    reason: str = ""
    attempts: int
    check: GateCheck | None = None
    updated_at: str | None = None
