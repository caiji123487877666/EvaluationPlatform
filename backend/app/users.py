"""用户管理（运维用）：

    python -m app.users add alice --display-name "Alice"   # 交互式输入密码
    python -m app.users passwd alice
    python -m app.users disable alice
    python -m app.users list
"""
import argparse
import asyncio
import getpass
import sys

from sqlalchemy import select

from app.db import SessionLocal
from app.models import User
from app.security import RESERVED_USERNAMES, hash_password


def _read_password() -> str:
    pw = getpass.getpass("密码: ")
    if len(pw) < 8:
        sys.exit("密码至少 8 位")
    if getpass.getpass("再输一次: ") != pw:
        sys.exit("两次输入不一致")
    return pw


async def _run(args) -> None:
    async with SessionLocal() as s:
        user = None
        if args.cmd != "list":
            user = (await s.execute(select(User).where(User.username == args.username))).scalar_one_or_none()
        if args.cmd == "add":
            if args.username.lower() in RESERVED_USERNAMES:
                sys.exit(f"{args.username} 是系统保留名（记录里代表 CLI / CI 或自动执行），请换一个用户名")
            if user is not None:
                sys.exit(f"用户已存在: {args.username}")
            s.add(User(username=args.username, display_name=args.display_name or args.username,
                       password_hash=hash_password(_read_password())))
        elif args.cmd == "list":
            for u in (await s.execute(select(User).order_by(User.username))).scalars():
                print(f"{u.username}\t{u.display_name}\t{'启用' if u.is_active else '停用'}")
            return
        else:
            if user is None:
                sys.exit(f"用户不存在: {args.username}")
            if args.cmd == "passwd":
                user.password_hash = hash_password(_read_password())
            elif args.cmd == "disable":
                user.is_active = False
        await s.commit()
        print("完成")


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m app.users")
    sub = p.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("username")
    add.add_argument("--display-name", default="")
    for name in ("passwd", "disable"):
        sub.add_parser(name).add_argument("username")
    sub.add_parser("list")
    asyncio.run(_run(p.parse_args()))


if __name__ == "__main__":
    main()
