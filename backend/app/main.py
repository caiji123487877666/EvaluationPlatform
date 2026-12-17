"""FastAPI 应用入口。"""
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import api_router
from app.config import validate_startup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("eval-platform")

app = FastAPI(title="Eval Platform", version="0.2.0",
              description="AI 大模型评测平台（内部）· 方案 v1.2")


@app.on_event("startup")
async def startup():
    validate_startup()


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
