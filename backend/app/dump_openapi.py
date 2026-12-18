"""把 OpenAPI 文档打印到标准输出，供前端生成类型：frontend `npm run gen:api` 会调用。"""
import json
import sys
import logging

logging.disable(logging.CRITICAL)  # 别让启动日志混进 JSON

from app.main import app  # noqa: E402

# 固定用 UTF-8 输出：中文 Windows 控制台默认 GBK，遇到 “−” 之类字符会直接报错
sys.stdout.reconfigure(encoding="utf-8")
print(json.dumps(app.openapi(), ensure_ascii=False, indent=2))
