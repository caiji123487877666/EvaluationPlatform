"""数据模型：对应方案 v1.1 第 6 章 ER 设计。

核心约束：
- SAMPLE 挂在数据集版本下不可变；
- GENERATION 落盘原始输出（两阶段分离，重评分零重复推理）；
- EVAL_RESULT 一行一评分器（含 grader_version），回溯补跑不破坏旧数据。
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


JSONBCompat = JSON().with_variant(JSONB, "postgresql")


class Dataset(Base):
    __tablename__ = "datasets"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    type: Mapped[str] = mapped_column(String(16), default="qa")  # qa|rag|agent
    is_holdout: Mapped[bool] = mapped_column(Boolean, default=False)  # 不公开集，仅发布用
    mask_outbound: Mapped[bool] = mapped_column(Boolean, default=False)  # 出站请求额外脱敏开关
    owner_id: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    versions: Mapped[list["DatasetVersion"]] = relationship(back_populates="dataset")


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (UniqueConstraint("dataset_id", "version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot_uri: Mapped[str] = mapped_column(String(512), default="")  # MinIO 路径
    commit_msg: Mapped[str] = mapped_column(String(512), default="")
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    dataset: Mapped[Dataset] = relationship(back_populates="versions")


class Sample(Base):
    __tablename__ = "samples"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    version_id: Mapped[str] = mapped_column(ForeignKey("dataset_versions.id"), index=True)
    input: Mapped[dict] = mapped_column(JSONBCompat)  # 预留 turns/steps 字段支持多轮/Agent
    reference: Mapped[dict] = mapped_column(JSONBCompat, default=dict)  # 金标答案
    tags: Mapped[dict] = mapped_column(JSONBCompat, default=dict)


class ModelEndpoint(Base):
    __tablename__ = "model_endpoints"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    provider: Mapped[str] = mapped_column(String(64), default="openai-compatible")
    base_url: Mapped[str] = mapped_column(String(512))
    model: Mapped[str] = mapped_column(String(128))
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="")  # Fernet 加密落库
    default_params: Mapped[dict] = mapped_column(JSONBCompat, default=dict)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=60)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Grader(Base):
    __tablename__ = "graders"
    __table_args__ = (UniqueConstraint("name", "version"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(16))  # rule|similarity|judge
    version: Mapped[int] = mapped_column(Integer, default=1)
    config: Mapped[dict] = mapped_column(JSONBCompat, default=dict)  # 正则/Schema/Rubric/评委模型
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EvalTask(Base):
    __tablename__ = "eval_tasks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(256), default="")
    dataset_version_id: Mapped[str] = mapped_column(ForeignKey("dataset_versions.id"))
    endpoint_id: Mapped[str] = mapped_column(ForeignKey("model_endpoints.id"))
    config_snapshot: Mapped[dict] = mapped_column(JSONBCompat)  # 不可变快照
    phase: Mapped[str] = mapped_column(String(16), default="generate")  # generate|score|aggregate|done
    tier: Mapped[str] = mapped_column(String(8), default="full")  # smoke|full
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|running|paused|done|failed|cancelled
    n_runs: Mapped[int] = mapped_column(Integer, default=1)  # 重复采样次数（关键评测 n=3）
    generation_source_id: Mapped[str] = mapped_column(String(32), default="")  # rescore 溯源：生成产物所属任务
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    cost_stats: Mapped[dict] = mapped_column(JSONBCompat, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    graders: Mapped[list["TaskGrader"]] = relationship(back_populates="task")


class TaskGrader(Base):
    __tablename__ = "task_graders"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"), index=True)
    grader_id: Mapped[str] = mapped_column(ForeignKey("graders.id"))
    grader_version: Mapped[int] = mapped_column(Integer)
    weight: Mapped[float] = mapped_column(Float, default=1.0)  # 质量分加权权重

    task: Mapped[EvalTask] = relationship(back_populates="graders")


class Generation(Base):
    """阶段一产物：原始输出落盘，重评分时直接复用，不再推理。

    (task_id, sample_id, run_index) 唯一：arq 重试重放时幂等，不重复计入。
    """

    __tablename__ = "generations"
    __table_args__ = (UniqueConstraint("task_id", "sample_id", "run_index",
                                       name="uq_generation_run"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"), index=True)
    sample_id: Mapped[str] = mapped_column(ForeignKey("samples.id"), index=True)
    run_index: Mapped[int] = mapped_column(Integer, default=0)  # 重复采样第 n 次
    raw_output_uri: Mapped[str] = mapped_column(String(512), default="")  # MinIO 路径
    error: Mapped[str] = mapped_column(Text, default="")  # 推理失败记录，评分记 0
    system_fingerprint: Mapped[str] = mapped_column(String(128), default="")
    served_model_version: Mapped[str] = mapped_column(String(128), default="")
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class EvalResult(Base):
    """阶段二产物：一行一评分器，含 grader_version。error 非空不计入聚合。"""

    __tablename__ = "eval_results"
    __table_args__ = (UniqueConstraint("generation_id", "grader_id",
                                       name="uq_result_grader"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id"), index=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"), index=True)
    grader_id: Mapped[str] = mapped_column(ForeignKey("graders.id"))
    grader_version: Mapped[int] = mapped_column(Integer)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    passed: Mapped[bool] = mapped_column(Boolean, default=True)  # 规则硬门槛一票否决
    error: Mapped[str] = mapped_column(Text, default="")  # 评分器自身错误（如 Judge 解析失败）
    detail: Mapped[dict] = mapped_column(JSONBCompat, default=dict)  # 评分理由
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"), index=True)
    metrics: Mapped[dict] = mapped_column(JSONBCompat, default=dict)  # 均值/方差/CI
    html_uri: Mapped[str] = mapped_column(String(512), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Baseline(Base):
    __tablename__ = "baselines"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"))
    thresholds: Mapped[dict] = mapped_column(JSONBCompat, default=dict)  # 显著性阈值
    approval: Mapped[dict] = mapped_column(JSONBCompat, default=dict)  # 提案人/复核人
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class BaselineCheck(Base):
    """门禁检查记录：只追加不修改。基线任务会更换，因此记下检查当时的 baseline_task_id。"""

    __tablename__ = "baseline_checks"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    baseline_id: Mapped[str] = mapped_column(ForeignKey("baselines.id"), index=True)
    baseline_task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"))
    candidate_task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"))
    tier: Mapped[str] = mapped_column(String(8))
    passed: Mapped[bool] = mapped_column(Boolean)
    effect_threshold: Mapped[float] = mapped_column(Float)
    comparison: Mapped[dict] = mapped_column(JSONBCompat)  # 配对差值与 CI
    evidence: Mapped[list] = mapped_column(JSONBCompat, default=list)  # 差距最大的 badcase
    triggered_by: Mapped[str] = mapped_column(String(64), default="")  # 用户名，或 service（CLI / CI）
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AutoGateRun(Base):
    """任务完成后自动门禁的执行记录：一个任务一行。

    建任务时写入 pending；Worker 用条件 UPDATE 抢占为 running（同一时刻只有一个执行者），
    结束时写 done（关联检查记录）或 skipped（写明原因）。running 停留太久视为执行者已挂，
    可被补漏任务重新抢占。
    """

    __tablename__ = "auto_gate_runs"

    task_id: Mapped[str] = mapped_column(ForeignKey("eval_tasks.id"), primary_key=True)
    baseline_id: Mapped[str] = mapped_column(String(32))  # 不加外键：基线删除后仍要能写「跳过」
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    check_id: Mapped[str | None] = mapped_column(ForeignKey("baseline_checks.id"), nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class User(Base):
    """平台用户：控制台登录与审批身份（两人审批的提案人/复核人取自登录身份）。

    CLI / CI 仍可用静态 API_TOKEN 调用，身份记为 service，不能参与审批。
    """

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(128), default="")
    password_hash: Mapped[str] = mapped_column(String(256))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
