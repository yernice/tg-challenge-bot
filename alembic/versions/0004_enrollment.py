"""Add challenge memberships and expiring access attempts."""

import sqlalchemy as sa
from alembic import op

revision = "0004_enrollment"
down_revision = "0003_challenges"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memberships",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("challenge_id", sa.BigInteger(), sa.ForeignKey("challenges.id"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "JOINED",
                "WITHDRAWN",
                "REMOVED",
                name="membership_status",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="JOINED",
            nullable=False,
        ),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("muted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("removal_reason", sa.Text()),
        sa.Column("revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.UniqueConstraint("challenge_id", "user_id", name="uq_memberships_challenge_user"),
        sa.CheckConstraint(
            "(status = 'JOINED') = (ended_at IS NULL)", name="ck_memberships_ended_at"
        ),
        sa.CheckConstraint("ended_at >= joined_at", name="ck_memberships_date_order"),
        sa.CheckConstraint("char_length(removal_reason) <= 300", name="ck_memberships_reason"),
        sa.CheckConstraint(
            "status = 'REMOVED' OR removal_reason IS NULL", name="ck_memberships_removed"
        ),
    )
    op.create_index("ix_memberships_challenge_status", "memberships", ["challenge_id", "status"])
    op.create_index("ix_memberships_user_status", "memberships", ["user_id", "status"])
    op.create_table(
        "access_attempts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("challenge_id", sa.BigInteger(), sa.ForeignKey("challenges.id"), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_index("ix_access_attempts_user_time", "access_attempts", ["user_id", "attempted_at"])
    op.create_index(
        "ix_access_attempts_user_challenge_time",
        "access_attempts",
        ["user_id", "challenge_id", "attempted_at"],
    )
    op.create_index("ix_access_attempts_expiry", "access_attempts", ["attempted_at", "id"])


def downgrade() -> None:
    op.drop_table("access_attempts")
    op.drop_table("memberships")
