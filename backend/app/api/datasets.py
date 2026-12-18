"""数据集与版本管理：版本快照不可变，样本写入 MinIO + Postgres。

脱敏策略：默认只在【导入时】对样本内容脱敏一次，避免评测输入在运行期被改写
导致失败归因失真；出站前脱敏由 Dataset.mask_outbound 按数据集显式开启。
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.api.console_schemas import DatasetList, VersionList
from app.db import get_db
from app.models import Dataset, DatasetVersion, Sample
from app.schemas import DatasetCreate, VersionCreate
from app.security import mask_payload, require_token

router = APIRouter(prefix="/datasets", tags=["datasets"], dependencies=[Depends(require_token)])


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


@router.post("", status_code=201)
async def create_dataset(req: DatasetCreate, db: AsyncSession = Depends(get_db)):
    ds = Dataset(name=req.name, type=req.type, is_holdout=req.is_holdout, owner_id=req.owner_id)
    db.add(ds)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        _err(409, "DATASET_EXISTS", f"数据集名称已存在: {req.name}")
    return {"id": ds.id, "name": ds.name}


@router.get("", response_model=DatasetList)
async def list_datasets(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Dataset).order_by(Dataset.created_at.desc()))).scalars().all()
    return {"items": [{"id": d.id, "name": d.name, "type": d.type, "is_holdout": d.is_holdout}
                      for d in rows]}


@router.post("/{dataset_id}/versions", status_code=201)
async def create_version(dataset_id: str, req: VersionCreate, db: AsyncSession = Depends(get_db)):
    ds = await db.get(Dataset, dataset_id)
    if ds is None:
        _err(404, "DATASET_NOT_FOUND", "数据集不存在")

    # 导入时脱敏一次（此后样本不可变，运行期不再改写评测输入）
    masked = [{"input": mask_payload(s.input), "reference": mask_payload(s.reference),
               "tags": s.tags} for s in req.samples]

    last_error: IntegrityError | None = None
    for _ in range(2):  # 并发建版本撞唯一约束时重算版本号重试一次
        next_ver = (await db.execute(
            select(func.coalesce(func.max(DatasetVersion.version), 0))
            .where(DatasetVersion.dataset_id == dataset_id))).scalar_one() + 1
        ver = DatasetVersion(dataset_id=dataset_id, version=next_ver,
                             commit_msg=req.commit_msg, sample_count=len(masked))
        db.add(ver)
        try:
            await db.flush()
            break
        except IntegrityError as e:
            await db.rollback()
            last_error = e
    else:
        _err(409, "VERSION_CONFLICT", f"版本号冲突，请重试: {last_error}")

    for s in masked:
        db.add(Sample(version_id=ver.id, input=s["input"], reference=s["reference"], tags=s["tags"]))
    # Git 式快照：整版样本落 MinIO，不可变
    ver.snapshot_uri = await storage.put_json(
        f"datasets/{dataset_id}/v{ver.version}.jsonl", masked)
    await db.commit()
    return {"id": ver.id, "version": ver.version, "sample_count": ver.sample_count,
            "snapshot_uri": ver.snapshot_uri}


@router.get("/{dataset_id}/versions", response_model=VersionList)
async def list_versions(dataset_id: str, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)
                             .order_by(DatasetVersion.version.desc()))).scalars().all()
    return {"items": [{"id": v.id, "version": v.version, "sample_count": v.sample_count,
                       "commit_msg": v.commit_msg, "snapshot_uri": v.snapshot_uri,
                       "created_at": v.created_at.isoformat() if v.created_at else None} for v in rows]}


@router.get("/versions/{version_id}/samples")
async def list_samples(version_id: str, cursor: str | None = None, limit: int = 50,
                       db: AsyncSession = Depends(get_db)):
    ver = await db.get(DatasetVersion, version_id)
    if ver is None:
        _err(404, "VERSION_NOT_FOUND", "数据集版本不存在")
    ds = await db.get(Dataset, ver.dataset_id)
    if ds is not None and ds.is_holdout:
        # hold-out 集只用于发布前终验，内容不进 API，防泄漏进训练/提示词
        _err(403, "HOLDOUT_RESTRICTED", "hold-out 数据集样本不对外提供读取")
    limit = min(limit, 200)
    stmt = select(Sample).where(Sample.version_id == version_id).order_by(Sample.id).limit(limit)
    if cursor:
        stmt = stmt.where(Sample.id > cursor)
    rows = (await db.execute(stmt)).scalars().all()
    return {"items": [{"id": s.id, "input": s.input, "reference": s.reference, "tags": s.tags}
                      for s in rows],
            "next_cursor": rows[-1].id if len(rows) == limit else None}
