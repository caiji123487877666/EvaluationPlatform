"""FastAPI 应用入口。"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import api_router
from app.config import validate_startup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("eval-platform")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # API 进程启动时做配置校验；Worker 进程不会走这里
    try:
        validate_startup()
    except Exception as e:
        logger.error("启动校验失败: %s", e)
        raise
    yield


app = FastAPI(title="Eval Platform", version="0.2.0",
              description="AI 大模型评测平台（内部）· 方案 v1.2",
              lifespan=lifespan)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    # 不把内部异常细节返回给客户端，只记日志
    logger.exception("unhandled error: %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500,
                        content={"error": {"code": "INTERNAL", "message": "内部错误，请查看服务端日志"}})


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


app.include_router(api_router)
