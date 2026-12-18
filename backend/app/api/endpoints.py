"""模型端点管理：API Key Fernet 加密落库，永不出现在响应中。"""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.console_schemas import EndpointList
from app.db import get_db
from app.models import ModelEndpoint
from app.schemas import EndpointCreate
from app.security import encrypt_secret, require_token

router = APIRouter(prefix="/model-endpoints", tags=["endpoints"], dependencies=[Depends(require_token)])


@router.post("")
async def create_endpoint(req: EndpointCreate, db: AsyncSession = Depends(get_db)):
    ep = ModelEndpoint(
        name=req.name, base_url=req.base_url, model=req.model, provider=req.provider,
        api_key_encrypted=encrypt_secret(req.api_key) if req.api_key else "",
        default_params=req.default_params, rpm_limit=req.rpm_limit,
    )
    db.add(ep)
    await db.commit()
    return {"id": ep.id, "name": ep.name}


@router.get("", response_model=EndpointList)
async def list_endpoints(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(ModelEndpoint).order_by(ModelEndpoint.created_at.desc()))).scalars().all()
    return {"items": [{"id": e.id, "name": e.name, "model": e.model, "base_url": e.base_url,
                       "rpm_limit": e.rpm_limit, "has_key": bool(e.api_key_encrypted)} for e in rows]}
