"""API 路由注册。"""
from fastapi import APIRouter

from app.api import baselines, compare, datasets, endpoints, eval_tasks, graders

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(datasets.router)
api_router.include_router(endpoints.router)
api_router.include_router(graders.router)
api_router.include_router(eval_tasks.router)
api_router.include_router(baselines.router)
api_router.include_router(compare.router)
