"""Pydantic 请求/响应模型。"""
from typing import Any, Literal

from pydantic import BaseModel, Field


class DatasetCreate(BaseModel):
    name: str
    type: Literal["qa", "rag", "agent"] = "qa"
    is_holdout: bool = False
    owner_id: str = ""


class SampleIn(BaseModel):
    input: dict
    reference: dict = Field(default_factory=dict)
    tags: dict = Field(default_factory=dict)


class VersionCreate(BaseModel):
    samples: list[SampleIn]
    commit_msg: str = ""


class EndpointCreate(BaseModel):
    name: str
    base_url: str
    model: str
    api_key: str = ""
    provider: str = "openai-compatible"
    default_params: dict = Field(default_factory=dict)
    rpm_limit: int = 60


class GraderCreate(BaseModel):
    name: str
    type: Literal["rule", "similarity", "judge"]
    config: dict = Field(default_factory=dict)


class TaskGraderIn(BaseModel):
    grader_id: str
    weight: float = 1.0


class EvalTaskCreate(BaseModel):
    name: str = ""
    dataset_version_id: str
    endpoint_id: str
    graders: list[TaskGraderIn]
    judge_endpoint_id: str | None = None  # 评委模型端点，须与被评模型隔离
    prompt_params: dict = Field(default_factory=dict)  # temperature 等推理参数
    tier: Literal["smoke", "full"] = "full"
    n_runs: int = Field(default=1, ge=1, le=10)
    budget_tokens: int | None = None  # 成本护栏：超 120% 自动暂停
    gate_baseline_id: str | None = None  # 任务完成后自动与这条基线做门禁检查


class RescoreRequest(BaseModel):
    graders: list[TaskGraderIn]  # 新评分器/Rubric 版本集合
    judge_endpoint_id: str | None = None


class BaselineCreate(BaseModel):
    name: str
    task_id: str
    effect_threshold: float = 0.03  # 显著劣化效应量阈值（0~1 归一化分差）


class ProposeRequest(BaseModel):
    task_id: str  # 提议作为新 golden baseline 的任务；提案人取自登录身份
    reason: str = ""


class DecisionRequest(BaseModel):
    """通过 / 驳回提案。proposed_at 给定时必须与当前提案一致：
    防止页面打开期间提案被撤回重提，复核人误批了没看过的内容。"""
    proposed_at: str | None = None


class BaselineCheckRequest(BaseModel):
    candidate_task_id: str
    tier: Literal["smoke", "full"] = "full"


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
