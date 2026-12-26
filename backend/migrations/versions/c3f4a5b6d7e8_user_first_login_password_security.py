"""Add must_change_password and password_changed_at to users

Revision ID: c3f4a5b6d7e8
Revises: b2e3f4a5c6d7
"""

from alembic import op
import sqlalchemy as sa


revision = "c3f4a5b6d7e8"
down_revision = "b2e3f4a5c6d7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name
    if insp.has_table("users"):
        cols = {c["name"] for c in insp.get_columns("users")}
        if "must_change_password" not in cols:
            op.add_column(
                "users",
                sa.Column(
                    "must_change_password",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.text("false") if dialect == "postgresql" else "0",
                ),
            )
        if "password_changed_at" not in cols:
            op.add_column(
                "users",
                sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("users"):
        cols = {c["name"] for c in insp.get_columns("users")}
        if "password_changed_at" in cols:
            op.drop_column("users", "password_changed_at")
        if "must_change_password" in cols:
            op.drop_column("users", "must_change_password")
