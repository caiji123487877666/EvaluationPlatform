"""FastAPI 应用入口。"""
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import api_router
from app.config import get_settings, validate_startup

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


def _mount_frontend(application: FastAPI) -> None:
    """前端构建产物存在时，由 API 进程直接提供控制台页面（单服务部署，免跨域）。

    /assets 下是带哈希的静态文件；其余非 /api 路径都回落到 index.html，交给前端路由。
    """
    dist = Path(get_settings().frontend_dist)
    index = dist / "index.html"
    if not index.is_file():
        logger.info("未找到前端构建产物 %s，只提供 API", dist)
        return
    if (dist / "assets").is_dir():
        application.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @application.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"error": {
                "code": "NOT_FOUND", "message": f"接口不存在: /{full_path}"}})
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)  # favicon 等根目录静态文件
        return FileResponse(index)


_mount_frontend(app)
