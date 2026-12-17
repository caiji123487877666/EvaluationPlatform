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
    n_runs: int = 1
    budget_tokens: int | None = None  # 成本护栏：超 120% 自动暂停


class RescoreRequest(BaseModel):
    graders: list[TaskGraderIn]  # 新评分器/Rubric 版本集合
    judge_endpoint_id: str | None = None


class BaselineCreate(BaseModel):
    name: str
    task_id: str
    effect_threshold: float = 0.03  # 显著劣化效应量阈值（0~1 归一化分差）


class PromoteRequest(BaseModel):
    task_id: str  # 新的 golden baseline 任务
    proposer: str
    reviewer: str  # 双确认：提案人与复核人不得相同


class BaselineCheckRequest(BaseModel):
    candidate_task_id: str
    tier: Literal["smoke", "full"] = "full"


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
