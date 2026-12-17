"""init: 初始建表（对应 models.py 全部 11 张表）。

后续模型变更用 `alembic revision --autogenerate -m "..."` 生成增量迁移，
不要手改本文件。

Revision ID: 0001_init
Create Date: 2026-12-17
"""
from alembic import op

revision = "0001_init"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.db import Base
    from app import models  # noqa: F401  确保模型注册到 metadata

    bind = op.get_bind()
    Base.metadata.create_all(bind)


def downgrade() -> None:
    from app.db import Base
    from app import models  # noqa: F401

    bind = op.get_bind()
    Base.metadata.drop_all(bind)
