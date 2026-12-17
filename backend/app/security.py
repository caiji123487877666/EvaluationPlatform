"""安全：Fernet 密钥加密 + 脱敏 + 简化 API Token 认证。

- 端点 API Key 用 Fernet 加密落库，主密钥走环境变量（生产应放独立密钥服务并季度轮换）；
- 脱敏默认只在【数据集导入时】做一次（改写评测输入会让失败归因失真）；
  出站前脱敏为按数据集开关（Dataset.mask_outbound），仅对确认含敏感信息的开放数据集启用；
- 一期认证为静态 API Token（P3 升级 JWT + RBAC）。
"""
import hmac
import re

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Header, HTTPException

from app.config import get_settings

# ---- Fernet 加解密 ----

def _fernet() -> Fernet:
    key = get_settings().master_key
    if not key:
        raise RuntimeError("MASTER_KEY 未配置，无法加解密端点密钥")
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt_secret(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise RuntimeError("端点密钥解密失败：主密钥不匹配") from e


# ---- 出站脱敏 ----

# 边界约束：不匹配长数字串中的子串、不匹配版本号（1.2.3.4）等正常内容


def _mask_ip(m: re.Match) -> str:
    """IPv4 与版本号在纯文本上不可完全区分，采用保守启发式：

    - 后紧跟字母数字（10.20.30.40x）→ 版本号，不脱敏；
    - 四段全是个位数（1.2.3.4、8.8.8.8）→ 与版本号撞型，不脱敏（宁漏不错改评测输入）；
    - 段值 > 255 → 非法 IP，不脱敏。
    """
    text = m.group(0)
    if m.end() < len(m.string) and m.string[m.end()].isalnum():
        return text
    octets = text.split(".")
    if all(len(o) == 1 for o in octets) or any(int(o) > 255 for o in octets):
        return text
    return "[IP]"


_PATTERNS: list[tuple[re.Pattern, "str | callable"]] = [
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[PHONE]"),
    (re.compile(r"(?<![\dXx])\d{17}[\dXx](?!\d)"), "[ID_CARD]"),
    (re.compile(r"(?<![A-Za-z0-9])(sk-[A-Za-z0-9]{16,}|AKIA[A-Z0-9]{16})(?![A-Za-z0-9])"), "[API_KEY]"),
    (re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w.-])"), "[EMAIL]"),
    (re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), _mask_ip),
]


def mask_text(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def mask_payload(value):
    """递归脱敏任意 JSON 结构，用于推理请求出站前。"""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, list):
        return [mask_payload(v) for v in value]
    if isinstance(value, dict):
        return {k: mask_payload(v) for k, v in value.items()}
    return value


# ---- 认证（一期简化） ----

async def require_token(authorization: str = Header(default="")) -> str:
    token = authorization.removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(token, get_settings().api_token):
        raise HTTPException(status_code=401, detail={"error": {"code": "UNAUTHORIZED", "message": "invalid token"}})
    return token
