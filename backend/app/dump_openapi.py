"""把 OpenAPI 文档打印到标准输出，供前端生成类型：frontend `npm run gen:api` 会调用。"""
import json
import logging

logging.disable(logging.CRITICAL)  # 别让启动日志混进 JSON

from app.main import app  # noqa: E402

print(json.dumps(app.openapi(), ensure_ascii=False, indent=2))
