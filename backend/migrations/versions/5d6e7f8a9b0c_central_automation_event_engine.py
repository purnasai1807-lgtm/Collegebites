"""Central automation event engine outbox table (Phase 2).

Revision ID: 5d6e7f8a9b0c
Revises: 4c5d6e7f8a9b
Create Date: 2026-12-06 18:45:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "5d6e7f8a9b0c"
down_revision: Union[str, Sequence[str], None] = "4c5d6e7f8a9b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    is_sqlite = bind.dialect.name == "sqlite"
    uuid_col = sa.String(36) if is_sqlite else sa.Uuid()

    if not insp.has_table("automation_events"):
        op.create_table(
            "automation_events",
            sa.Column("id", uuid_col, primary_key=True, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("event_key", sa.String(length=180), nullable=False),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("aggregate_type", sa.String(length=48), nullable=False),
            sa.Column("aggregate_id", sa.String(length=64), nullable=False),
            sa.Column(
                "canteen_id",
                uuid_col,
                sa.ForeignKey("canteens.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("correlation_id", sa.String(length=64), nullable=True),
            sa.Column(
                "causation_event_id",
                uuid_col,
                sa.ForeignKey("automation_events.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("payload_json", sa.JSON(), nullable=False),
            sa.Column("is_essential", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("locked_by", sa.String(length=80), nullable=True),
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("result_json", sa.JSON(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
        )
        op.create_index("ix_automation_events_event_key", "automation_events", ["event_key"], unique=True)
        op.create_index("ix_automation_events_event_type", "automation_events", ["event_type"], unique=False)
        op.create_index("ix_automation_events_canteen_id", "automation_events", ["canteen_id"], unique=False)
        op.create_index("ix_automation_events_correlation_id", "automation_events", ["correlation_id"], unique=False)
        op.create_index("ix_automation_events_status", "automation_events", ["status"], unique=False)
        op.create_index(
            "ix_auto_events_status_retry",
            "automation_events",
            ["status", "next_retry_at", "created_at"],
            unique=False,
        )
        op.create_index(
            "ix_auto_events_aggregate",
            "automation_events",
            ["aggregate_type", "aggregate_id", "created_at"],
            unique=False,
        )
        op.create_index(
            "ix_auto_events_canteen_type",
            "automation_events",
            ["canteen_id", "event_type", "created_at"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    if insp.has_table("automation_events"):
        op.drop_table("automation_events")
