# 构建上下文是仓库根目录（见 docker-compose.yml），前端与后端打进同一个镜像：
# API 进程直接提供控制台页面，单服务部署，免跨域。

# ---- 阶段一：构建前端 ----
FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# schema.d.ts 已随代码提交，这里不需要后端参与
RUN npm run build

# ---- 阶段二：后端运行时 ----
FROM python:3.12-slim
WORKDIR /srv
# 先复制源码再安装：packages.find 需要 app/ 存在，否则 app 包与 evalctl 入口都装不上
COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install --no-cache-dir .
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY --from=web /web/dist ./frontend_dist

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
