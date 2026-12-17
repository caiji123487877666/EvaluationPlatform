"""init: 最初的 11 张表（固定 v1 schema）。

后续 models.py 变更（加列/改约束/删表）用 `alembic revision --autogenerate -m "..."` 生成增量迁移；
本文件只描述最初版本，永远不要修改。

Revision ID: 0001_init
Create Date: 2026-12-17
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_init"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    JSON = postgresql.JSONB(astext_type=sa.Text())

    op.create_table("datasets",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(128), unique=True, nullable=False),
        sa.Column("type", sa.String(16), nullable=False, server_default="qa"),
        sa.Column("is_holdout", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("mask_outbound", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("owner_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table("dataset_versions",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("dataset_id", sa.String(32), sa.ForeignKey("datasets.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("snapshot_uri", sa.String(512), nullable=False, server_default=""),
        sa.Column("commit_msg", sa.String(512), nullable=False, server_default=""),
        sa.Column("sample_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("dataset_id", "version"),
    )
    op.create_index("ix_dataset_versions_dataset_id", "dataset_versions", ["dataset_id"])

    op.create_table("samples",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("version_id", sa.String(32), sa.ForeignKey("dataset_versions.id"), nullable=False),
        sa.Column("input", JSON, nullable=False),
        sa.Column("reference", JSON, nullable=False),
        sa.Column("tags", JSON, nullable=False),
    )
    op.create_index("ix_samples_version_id", "samples", ["version_id"])

    op.create_table("model_endpoints",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(128), unique=True, nullable=False),
        sa.Column("provider", sa.String(64), nullable=False, server_default="openai-compatible"),
        sa.Column("base_url", sa.String(512), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("api_key_encrypted", sa.Text, nullable=False, server_default=""),
        sa.Column("default_params", JSON, nullable=False),
        sa.Column("rpm_limit", sa.Integer, nullable=False, server_default="60"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table("graders",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("type", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("config", JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", "version"),
    )

    op.create_table("eval_tasks",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(256), nullable=False, server_default=""),
        sa.Column("dataset_version_id", sa.String(32), sa.ForeignKey("dataset_versions.id"), nullable=False),
        sa.Column("endpoint_id", sa.String(32), sa.ForeignKey("model_endpoints.id"), nullable=False),
        sa.Column("config_snapshot", JSON, nullable=False),
        sa.Column("phase", sa.String(16), nullable=False, server_default="generate"),
        sa.Column("tier", sa.String(8), nullable=False, server_default="full"),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("n_runs", sa.Integer, nullable=False, server_default="1"),
        sa.Column("generation_source_id", sa.String(32), nullable=False, server_default=""),
        sa.Column("progress", sa.Float, nullable=False, server_default="0"),
        sa.Column("cost_stats", JSON, nullable=False),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table("task_graders",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), nullable=False),
        sa.Column("grader_id", sa.String(32), sa.ForeignKey("graders.id"), nullable=False),
        sa.Column("grader_version", sa.Integer, nullable=False),
        sa.Column("weight", sa.Float, nullable=False, server_default="1"),
    )
    op.create_index("ix_task_graders_task_id", "task_graders", ["task_id"])

    op.create_table("generations",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), nullable=False),
        sa.Column("sample_id", sa.String(32), sa.ForeignKey("samples.id"), nullable=False),
        sa.Column("run_index", sa.Integer, nullable=False, server_default="0"),
        sa.Column("raw_output_uri", sa.String(512), nullable=False, server_default=""),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("system_fingerprint", sa.String(128), nullable=False, server_default=""),
        sa.Column("served_model_version", sa.String(128), nullable=False, server_default=""),
        sa.Column("tokens_used", sa.Integer, nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Float, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("task_id", "sample_id", "run_index", name="uq_generation_run"),
    )
    op.create_index("ix_generations_task_id", "generations", ["task_id"])
    op.create_index("ix_generations_sample_id", "generations", ["sample_id"])

    op.create_table("eval_results",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("generation_id", sa.String(32), sa.ForeignKey("generations.id"), nullable=False),
        sa.Column("task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), nullable=False),
        sa.Column("grader_id", sa.String(32), sa.ForeignKey("graders.id"), nullable=False),
        sa.Column("grader_version", sa.Integer, nullable=False),
        sa.Column("score", sa.Float, nullable=False, server_default="0"),
        sa.Column("passed", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("detail", JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("generation_id", "grader_id", name="uq_result_grader"),
    )
    op.create_index("ix_eval_results_generation_id", "eval_results", ["generation_id"])
    op.create_index("ix_eval_results_task_id", "eval_results", ["task_id"])

    op.create_table("reports",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), nullable=False),
        sa.Column("metrics", JSON, nullable=False),
        sa.Column("html_uri", sa.String(512), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_reports_task_id", "reports", ["task_id"])

    op.create_table("baselines",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(128), unique=True, nullable=False),
        sa.Column("task_id", sa.String(32), sa.ForeignKey("eval_tasks.id"), nullable=False),
        sa.Column("thresholds", JSON, nullable=False),
        sa.Column("approval", JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("baselines")
    op.drop_table("reports")
    op.drop_table("eval_results")
    op.drop_table("generations")
    op.drop_table("task_graders")
    op.drop_table("eval_tasks")
    op.drop_table("graders")
    op.drop_table("model_endpoints")
    op.drop_table("samples")
    op.drop_table("dataset_versions")
    op.drop_table("datasets")
