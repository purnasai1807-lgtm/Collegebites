"""Add email_otp_codes table for Brevo transactional email OTP verification and password reset.

Revision ID: f6c7d8e9a0b1
Revises: e5b6c7d8f9a0
"""

from alembic import op
import sqlalchemy as sa


revision = "f6c7d8e9a0b1"
down_revision = "e5b6c7d8f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("email_otp_codes"):
        op.create_table(
            "email_otp_codes",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("email", sa.String(160), nullable=False),
            sa.Column(
                "user_id",
                sa.Uuid(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("purpose", sa.String(32), nullable=False),
            sa.Column("otp_hash", sa.String(128), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("ip_address", sa.String(64), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("verification_token_hash", sa.String(128), nullable=True),
            sa.Column("verification_token_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("verification_token_hash", name="uq_email_otp_verification_token_hash"),
        )
        op.create_index("ix_email_otp_codes_email", "email_otp_codes", ["email"])
        op.create_index("ix_email_otp_codes_user_id", "email_otp_codes", ["user_id"])
        op.create_index("ix_email_otp_codes_purpose", "email_otp_codes", ["purpose"])
        op.create_index("ix_email_otp_email_purpose_created", "email_otp_codes", ["email", "purpose", "created_at"])
        op.create_index("ix_email_otp_expires_at", "email_otp_codes", ["expires_at"])
        op.create_index("ix_email_otp_ip_created", "email_otp_codes", ["ip_address", "created_at"])
        op.create_index("ix_email_otp_ver_tok_hash", "email_otp_codes", ["verification_token_hash"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("email_otp_codes"):
        op.drop_table("email_otp_codes")
