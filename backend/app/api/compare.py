"""多任务横向对比：强制同一数据集版本，输出均值±CI 与配对显著性结论。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.baselines import _sample_scores
from app.db import get_db
from app.models import EvalTask
from app.security import require_token
from app.stats import bootstrap_ci, paired_bootstrap

router = APIRouter(prefix="/compare", tags=["compare"], dependencies=[Depends(require_token)])


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


@router.get("")
async def compare_tasks(task_ids: str, db: AsyncSession = Depends(get_db)):
    ids = [t.strip() for t in task_ids.split(",") if t.strip()]
    if len(ids) < 2:
        _err(422, "NEED_TWO_TASKS", "至少传入 2 个 task_id")

    tasks = [(await db.get(EvalTask, tid)) for tid in ids]
    if any(t is None for t in tasks):
        _err(404, "TASK_NOT_FOUND", "存在无效 task_id")
    if any(t.status != "done" for t in tasks):
        _err(409, "TASK_NOT_DONE", "存在未完成的任务，不能拿部分结果做对比")
    version_ids = {t.dataset_version_id for t in tasks}
    if len(version_ids) > 1:
        _err(422, "VERSION_MISMATCH", "对比任务必须基于同一数据集版本")

    per_task = {t.id: await _sample_scores(db, t) for t in tasks}
    anchor = tasks[0].id
    common = sorted(set.intersection(*[set(v) for v in per_task.values()]))

    series = []
    for t in tasks:
        scores = per_task[t.id]
        vals = [scores[s] for s in common if s in scores]
        ci = bootstrap_ci(vals)
        entry = {"task_id": t.id, "name": t.name, "endpoint_id": t.endpoint_id,
                 **{k: round(v, 4) if isinstance(v, float) else v for k, v in ci.items()}}
        if t.id != anchor and common:
            comp = paired_bootstrap([per_task[anchor][s] for s in common],
                                    [per_task[t.id][s] for s in common])
            entry["vs_anchor"] = {k: round(v, 4) if isinstance(v, float) else v
                                  for k, v in comp.items()}
        series.append(entry)
    return {"anchor_task_id": anchor, "paired_samples": len(common), "series": series}
