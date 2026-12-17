"""evalctl：一期主交互入口（Web 控制台 P2 起建设）。

用法示例：
    evalctl dataset create --name faq --type qa
    evalctl dataset upload faq --file samples.jsonl --msg "首版"
    evalctl endpoint add --name qwen --base-url http://.../v1 --model qwen-plus --api-key sk-...
    evalctl grader add --name fmt --type rule --config '{"must_match":["。"]}'
    evalctl task run --dataset-version <id> --endpoint <id> --grader <id> --tier smoke
    evalctl task status <task_id>
    evalctl baseline check <baseline_id> --candidate <task_id>
"""
import json
import os
import uuid

import httpx
import typer
from rich import print_json
from rich.console import Console

app = typer.Typer(help="Eval Platform CLI", no_args_is_help=True)
dataset_app = typer.Typer(no_args_is_help=True)
endpoint_app = typer.Typer(no_args_is_help=True)
grader_app = typer.Typer(no_args_is_help=True)
task_app = typer.Typer(no_args_is_help=True)
baseline_app = typer.Typer(no_args_is_help=True)
app.add_typer(dataset_app, name="dataset")
app.add_typer(endpoint_app, name="endpoint")
app.add_typer(grader_app, name="grader")
app.add_typer(task_app, name="task")
app.add_typer(baseline_app, name="baseline")

console = Console()
BASE_URL = os.environ.get("EVAL_API", "http://localhost:8000")
TOKEN = os.environ.get("EVAL_TOKEN", "dev-token")


def _req(method: str, path: str, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {TOKEN}"
    resp = httpx.request(method, f"{BASE_URL}{path}", headers=headers, timeout=60, **kwargs)
    if resp.status_code >= 400:
        console.print(f"[red]{resp.status_code}[/red] {resp.text}")
        raise typer.Exit(1)
    return resp.json()


def _show(data):
    print_json(json.dumps(data, ensure_ascii=False))


@dataset_app.command("create")
def dataset_create(name: str, type: str = "qa", holdout: bool = False):
    _show(_req("POST", "/api/v1/datasets",
               json={"name": name, "type": type, "is_holdout": holdout}))


@dataset_app.command("upload")
def dataset_upload(dataset_id: str, file: str, msg: str = ""):
    """上传 JSONL：每行 {"input": {...}, "reference": {...}, "tags": {...}}"""
    samples = [json.loads(line) for line in open(file, encoding="utf-8") if line.strip()]
    _show(_req("POST", f"/api/v1/datasets/{dataset_id}/versions",
               json={"samples": samples, "commit_msg": msg}))


@endpoint_app.command("add")
def endpoint_add(name: str, base_url: str, model: str, api_key: str = "", rpm: int = 60):
    _show(_req("POST", "/api/v1/model-endpoints",
               json={"name": name, "base_url": base_url, "model": model,
                     "api_key": api_key, "rpm_limit": rpm}))


@endpoint_app.command("list")
def endpoint_list():
    _show(_req("GET", "/api/v1/model-endpoints"))


@grader_app.command("add")
def grader_add(name: str, type: str, config: str = "{}"):
    _show(_req("POST", "/api/v1/graders",
               json={"name": name, "type": type, "config": json.loads(config)}))


@grader_app.command("list")
def grader_list():
    _show(_req("GET", "/api/v1/graders"))


@task_app.command("run")
def task_run(dataset_version: str, endpoint: str, grader: list[str],
             judge_endpoint: str = "", tier: str = "full", n_runs: int = 1,
             name: str = "", budget_tokens: int | None = None,
             params: str = "{}"):
    body = {
        "name": name, "dataset_version_id": dataset_version, "endpoint_id": endpoint,
        "graders": [{"grader_id": g} for g in grader],
        "judge_endpoint_id": judge_endpoint or None,
        "prompt_params": json.loads(params), "tier": tier, "n_runs": n_runs,
        "budget_tokens": budget_tokens,
    }
    _show(_req("POST", "/api/v1/eval-tasks", json=body,
               headers={"Idempotency-Key": uuid.uuid4().hex}))


@task_app.command("status")
def task_status(task_id: str):
    _show(_req("GET", f"/api/v1/eval-tasks/{task_id}"))


@task_app.command("cancel")
def task_cancel(task_id: str):
    _show(_req("POST", f"/api/v1/eval-tasks/{task_id}:cancel"))


@task_app.command("resume")
def task_resume(task_id: str, budget: int | None = None):
    """恢复暂停的任务（成本护栏 / 限流重试耗尽），可选调高 token 预算。"""
    params = {"new_budget": budget} if budget is not None else None
    _show(_req("POST", f"/api/v1/eval-tasks/{task_id}:resume", params=params))


@task_app.command("rescore")
def task_rescore(task_id: str, grader: list[str], judge_endpoint: str = ""):
    _show(_req("POST", f"/api/v1/eval-tasks/{task_id}:rescore",
               json={"graders": [{"grader_id": g} for g in grader],
                     "judge_endpoint_id": judge_endpoint or None}))


@task_app.command("compare")
def task_compare(task_ids: str):
    """多任务对比：evalctl task compare id1,id2,id3"""
    _show(_req("GET", f"/api/v1/compare?task_ids={task_ids}"))


@baseline_app.command("create")
def baseline_create(name: str, task_id: str, effect_threshold: float = 0.03):
    _show(_req("POST", "/api/v1/baselines",
               json={"name": name, "task_id": task_id,
                     "effect_threshold": effect_threshold}))


@baseline_app.command("check")
def baseline_check(baseline_id: str, candidate: str, tier: str = "full"):
    """CI 门禁：显著劣化时退出码为 1，供流水线拦截。"""
    result = _req("POST", f"/api/v1/baselines/{baseline_id}/check",
                  json={"candidate_task_id": candidate, "tier": tier})
    _show(result)
    if not result.get("pass", False):
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
