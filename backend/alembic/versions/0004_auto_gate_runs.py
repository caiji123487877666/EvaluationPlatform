"""auto_gate_runs: 任务完成后自动门禁的执行记录（抢占、跳过原因、补漏）。

Revision ID: 0004_auto_gate_runs
Revises: 0003_baseline_checks
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_auto_gate_runs"
down_revision = "0003_baseline_checks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("auto_gate_runs",
        sa.Column("task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), primary_key=True),
        sa.Column("baseline_id", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("check_id", sa.String(32), sa.ForeignKey("baseline_checks.id"), nullable=True),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_auto_gate_runs_status", "auto_gate_runs", ["status"])


def downgrade() -> None:
    op.drop_table("auto_gate_runs")
