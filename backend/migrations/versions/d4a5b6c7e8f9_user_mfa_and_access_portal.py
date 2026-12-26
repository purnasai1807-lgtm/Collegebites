"""Add TOTP MFA columns to users for privileged accounts (College Owner & Super Admin)

Revision ID: d4a5b6c7e8f9
Revises: c3f4a5b6d7e8
"""

from alembic import op
import sqlalchemy as sa


revision = "d4a5b6c7e8f9"
down_revision = "c3f4a5b6d7e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name
    bool_false = sa.text("false") if dialect == "postgresql" else "0"

    if insp.has_table("users"):
        cols = {c["name"] for c in insp.get_columns("users")}
        additions = [
            ("mfa_enabled", sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=bool_false)),
            ("mfa_required", sa.Column("mfa_required", sa.Boolean(), nullable=False, server_default=bool_false)),
            ("mfa_secret_encrypted", sa.Column("mfa_secret_encrypted", sa.Text(), nullable=True)),
            ("mfa_pending_secret_encrypted", sa.Column("mfa_pending_secret_encrypted", sa.Text(), nullable=True)),
            ("mfa_recovery_codes_hashes", sa.Column("mfa_recovery_codes_hashes", sa.JSON(), nullable=True)),
            ("mfa_verified_at", sa.Column("mfa_verified_at", sa.DateTime(timezone=True), nullable=True)),
        ]
        for col_name, col_obj in additions:
            if col_name not in cols:
                op.add_column("users", col_obj)

        # Require MFA by default for existing COLLEGE_OWNER and super_admin accounts
        if dialect == "postgresql" and insp.has_table("user_roles") and insp.has_table("roles"):
            op.execute(
                """
                UPDATE users
                SET mfa_required = true
                WHERE id IN (
                    SELECT ur.user_id
                    FROM user_roles ur
                    JOIN roles r ON r.id = ur.role_id
                    WHERE r.name IN ('COLLEGE_OWNER', 'super_admin')
                )
                """
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("users"):
        cols = {c["name"] for c in insp.get_columns("users")}
        for col_name in (
            "mfa_verified_at",
            "mfa_recovery_codes_hashes",
            "mfa_pending_secret_encrypted",
            "mfa_secret_encrypted",
            "mfa_required",
            "mfa_enabled",
        ):
            if col_name in cols:
                op.drop_column("users", col_name)
