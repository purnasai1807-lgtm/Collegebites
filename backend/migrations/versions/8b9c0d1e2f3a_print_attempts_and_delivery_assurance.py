"""Add durable print_attempts table and print delivery assurance columns

Revision ID: 8b9c0d1e2f3a
Revises: 7a8b9c0d1e2f
"""

from alembic import op
import sqlalchemy as sa


revision = "8b9c0d1e2f3a"
down_revision = "7a8b9c0d1e2f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table("printer_devices"):
        p_cols = {c["name"] for c in insp.get_columns("printer_devices")}
        if "last_successful_print_at" not in p_cols:
            op.add_column("printer_devices", sa.Column("last_successful_print_at", sa.DateTime(timezone=True), nullable=True))
        if "hardware_flags" not in p_cols:
            op.add_column("printer_devices", sa.Column("hardware_flags", sa.JSON(), nullable=True))

    if insp.has_table("receipt_print_jobs"):
        j_cols = {c["name"] for c in insp.get_columns("receipt_print_jobs")}
        if "delivery_stage" not in j_cols:
            op.add_column(
                "receipt_print_jobs",
                sa.Column("delivery_stage", sa.String(length=32), nullable=False, server_default="queued"),
            )
        if "completion_confirmed" not in j_cols:
            op.add_column(
                "receipt_print_jobs",
                sa.Column("completion_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
            )
        if "confirmation_source" not in j_cols:
            op.add_column("receipt_print_jobs", sa.Column("confirmation_source", sa.String(length=48), nullable=True))
        if "failure_code" not in j_cols:
            op.add_column("receipt_print_jobs", sa.Column("failure_code", sa.String(length=48), nullable=True))
        if "reconciled_by_user_id" not in j_cols:
            op.add_column("receipt_print_jobs", sa.Column("reconciled_by_user_id", sa.UUID(), nullable=True))
        if "reconciled_at" not in j_cols:
            op.add_column("receipt_print_jobs", sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True))
        if "reconciliation_notes" not in j_cols:
            op.add_column("receipt_print_jobs", sa.Column("reconciliation_notes", sa.String(length=255), nullable=True))

    if not insp.has_table("print_attempts"):
        op.create_table(
            "print_attempts",
            sa.Column("id", sa.UUID(), nullable=False),
            sa.Column("print_job_id", sa.UUID(), nullable=False),
            sa.Column("printer_device_id", sa.UUID(), nullable=True),
            sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="printing"),
            sa.Column("delivery_stage", sa.String(length=32), nullable=False, server_default="accepted"),
            sa.Column("completion_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("confirmation_source", sa.String(length=48), nullable=True),
            sa.Column("failure_code", sa.String(length=48), nullable=True),
            sa.Column("failure_reason", sa.String(length=255), nullable=True),
            sa.Column("bytes_sent", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("segments_sent", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("metadata_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["print_job_id"], ["receipt_print_jobs.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["printer_device_id"], ["printer_devices.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_print_attempts_print_job_id", "print_attempts", ["print_job_id"])
        op.create_index("ix_print_attempts_printer_device_id", "print_attempts", ["printer_device_id"])
        op.create_index("ix_print_attempts_job_attempt", "print_attempts", ["print_job_id", "attempt_number"])
        op.create_index("ix_print_attempts_status_created", "print_attempts", ["status", "created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("print_attempts"):
        op.drop_table("print_attempts")
    if insp.has_table("receipt_print_jobs"):
        j_cols = {c["name"] for c in insp.get_columns("receipt_print_jobs")}
        for col in (
            "reconciliation_notes",
            "reconciled_at",
            "reconciled_by_user_id",
            "failure_code",
            "confirmation_source",
            "completion_confirmed",
            "delivery_stage",
        ):
            if col in j_cols:
                op.drop_column("receipt_print_jobs", col)
    if insp.has_table("printer_devices"):
        p_cols = {c["name"] for c in insp.get_columns("printer_devices")}
        for col in ("hardware_flags", "last_successful_print_at"):
            if col in p_cols:
                op.drop_column("printer_devices", col)
