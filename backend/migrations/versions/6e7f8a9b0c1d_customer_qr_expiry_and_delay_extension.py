"""Add server-timestamped Customer QR validity and authorized delay extension columns.

Revision ID: 6e7f8a9b0c1d
Revises: 5d6e7f8a9b0c
Create Date: 2026-12-07 18:20:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "6e7f8a9b0c1d"
down_revision: Union[str, Sequence[str], None] = "5d6e7f8a9b0c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    is_sqlite = bind.dialect.name == "sqlite"
    uuid_col = sa.String(36) if is_sqlite else sa.Uuid()

    if insp.has_table("order_qr_codes"):
        existing_cols = {c["name"] for c in insp.get_columns("order_qr_codes")}
        if "issued_at" not in existing_cols:
            op.add_column("order_qr_codes", sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True))
        if "valid_until" not in existing_cols:
            op.add_column("order_qr_codes", sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True))
        if "extended_until" not in existing_cols:
            op.add_column("order_qr_codes", sa.Column("extended_until", sa.DateTime(timezone=True), nullable=True))
        if "extension_reason" not in existing_cols:
            op.add_column("order_qr_codes", sa.Column("extension_reason", sa.String(length=255), nullable=True))
        if "extended_by_user_id" not in existing_cols:
            op.add_column(
                "order_qr_codes",
                sa.Column(
                    "extended_by_user_id",
                    uuid_col,
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            )
        if "extension_count" not in existing_cols:
            op.add_column(
                "order_qr_codes",
                sa.Column("extension_count", sa.Integer(), nullable=False, server_default="0"),
            )

        if not is_sqlite:
            op.execute(
                sa.text(
                    """
                    UPDATE order_qr_codes AS q
                    SET
                        issued_at = COALESCE(q.issued_at, o.confirmed_at, q.created_at),
                        valid_until = COALESCE(
                            q.valid_until,
                            o.prep_deadline_at,
                            COALESCE(o.confirmed_at, q.created_at) + INTERVAL '30 minutes'
                        )
                    FROM orders AS o
                    WHERE o.id = q.order_id
                      AND (q.issued_at IS NULL OR q.valid_until IS NULL)
                    """
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    if insp.has_table("order_qr_codes"):
        existing_cols = {c["name"] for c in insp.get_columns("order_qr_codes")}
        for col in (
            "extension_count",
            "extended_by_user_id",
            "extension_reason",
            "extended_until",
            "valid_until",
            "issued_at",
        ):
            if col in existing_cols:
                op.drop_column("order_qr_codes", col)
