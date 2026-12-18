"""评分器管理：同名自动递增版本，Rubric/规则变更即新版本。配置在创建时校验。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.console_schemas import GraderList, TierInfo
from app.config import get_settings
from app.db import get_db
from app.graders import validate_grader_config
from app.models import Grader
from app.schemas import GraderCreate
from app.security import require_token

router = APIRouter(prefix="/graders", tags=["graders"], dependencies=[Depends(require_token)])


def _err(status: int, code: str, message: str):
    raise HTTPException(status_code=status, detail={"error": {"code": code, "message": message}})


@router.post("", status_code=201)
async def create_grader(req: GraderCreate, db: AsyncSession = Depends(get_db)):
    # 配置校验前置：正则编译、ReDoS 启发式、JSON Schema 合法性
    errors = validate_grader_config(req.type, req.config)
    if errors:
        _err(422, "INVALID_GRADER_CONFIG", "; ".join(errors))

    last_error: IntegrityError | None = None
    for _ in range(2):  # 并发撞 (name, version) 唯一约束时重算版本号重试一次
        next_ver = (await db.execute(
            select(func.coalesce(func.max(Grader.version), 0))
            .where(Grader.name == req.name))).scalar_one() + 1
        g = Grader(name=req.name, type=req.type, version=next_ver, config=req.config)
        db.add(g)
        try:
            await db.commit()
            return {"id": g.id, "name": g.name, "version": g.version}
        except IntegrityError as e:
            await db.rollback()
            last_error = e
    _err(409, "VERSION_CONFLICT", f"版本号冲突，请重试: {last_error}")


@router.get("", response_model=GraderList)
async def list_graders(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Grader).order_by(Grader.name, Grader.version.desc()))).scalars().all()
    return {"items": [{"id": g.id, "name": g.name, "type": g.type, "version": g.version,
                       "config": g.config} for g in rows]}


# 放在评分器路由下只是为了少开一个模块：新建任务页要知道冒烟抽多少条
tier_router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[Depends(require_token)])


@tier_router.get("/tiers", response_model=TierInfo)
async def tier_info():
    return {"smoke_sample_size": get_settings().smoke_sample_size}
