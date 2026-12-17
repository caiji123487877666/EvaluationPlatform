"""baseline_checks: 门禁检查记录（每次给出结论的检查都落库，供控制台查看历史）。

Revision ID: 0003_baseline_checks
Revises: 0002_users
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0003_baseline_checks"
down_revision = "0002_users"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


def upgrade() -> None:
    op.create_table("baseline_checks",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("baseline_id", sa.String(32), sa.ForeignKey("baselines.id"), nullable=False),
        sa.Column("baseline_task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), nullable=False),
        sa.Column("candidate_task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), nullable=False),
        sa.Column("tier", sa.String(8), nullable=False),
        sa.Column("passed", sa.Boolean, nullable=False),
        sa.Column("effect_threshold", sa.Float, nullable=False),
        sa.Column("comparison", JSON, nullable=False),
        sa.Column("evidence", JSON, nullable=False),
        sa.Column("triggered_by", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_baseline_checks_baseline_id", "baseline_checks", ["baseline_id"])


def downgrade() -> None:
    op.drop_table("baseline_checks")
