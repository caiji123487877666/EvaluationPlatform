"""控制台登录：用户名密码换 JWT。用户由运维用 `python -m app.users add <name>` 创建。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.models import User
from app.security import Principal, issue_jwt, require_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class UserView(BaseModel):
    username: str
    display_name: str
    kind: str


class LoginResponse(BaseModel):
    access_token: str
    expires_at: str
    user: UserView


@router.post("/login", response_model=LoginResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.username == req.username))).scalar_one_or_none()
    # 用户不存在与密码错误返回同一提示，不暴露账号是否存在
    if user is None or not user.is_active or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail={"error": {
            "code": "LOGIN_FAILED", "message": "用户名或密码不正确"}})
    token, expires = issue_jwt(user.username)
    return LoginResponse(access_token=token, expires_at=expires.isoformat(),
                         user=UserView(username=user.username,
                                       display_name=user.display_name or user.username, kind="user"))


@router.get("/me", response_model=UserView)
async def me(principal: Principal = Depends(require_token), db: AsyncSession = Depends(get_db)):
    if not principal.is_user:
        return UserView(username=principal.username, display_name="服务账号", kind=principal.kind)
    user = (await db.execute(select(User).where(User.username == principal.username))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail={"error": {
            "code": "UNAUTHORIZED", "message": "账号不存在或已停用"}})
    return UserView(username=user.username, display_name=user.display_name or user.username, kind="user")
