"""Add persistent notification settings and the delivery outbox."""

import sqlalchemy as sa
from alembic import op

revision = "0006_notifications"
down_revision = "0005_progress"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("reminders_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.add_column("users", sa.Column("unreachable_at", sa.DateTime(timezone=True)))
    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "membership_id", sa.BigInteger(), sa.ForeignKey("memberships.id"), nullable=False
        ),
        sa.Column(
            "kind",
            sa.Enum(
                "DAILY",
                "WEEKLY",
                "MONTHLY",
                "START",
                "FINAL",
                "CANCEL",
                name="notification_kind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("period_key", sa.Date(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "CLAIMED",
                "SENT",
                "SKIPPED",
                "FAILED",
                "EXPIRED",
                name="notification_status",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_until", sa.DateTime(timezone=True)),
        sa.Column("claim_token", sa.Uuid()),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("sanitized_error", sa.Text()),
        sa.UniqueConstraint("membership_id", "kind", "period_key", name="uq_notification_slot"),
        sa.CheckConstraint("attempts >= 0", name="ck_notification_attempts"),
        sa.CheckConstraint("expires_at > due_at", name="ck_notification_expiry"),
        sa.CheckConstraint(
            "(status = 'CLAIMED' AND claim_token IS NOT NULL AND claim_until IS NOT NULL) OR "
            "(status <> 'CLAIMED' AND claim_token IS NULL AND claim_until IS NULL)",
            name="ck_notification_claim",
        ),
        sa.CheckConstraint(
            "(status = 'SENT') = (sent_at IS NOT NULL)", name="ck_notification_sent"
        ),
    )
    op.create_index(
        "ix_notification_status_next_attempt", "notification_outbox", ["status", "next_attempt_at"]
    )
    op.create_index(
        "ix_notification_status_claim_until", "notification_outbox", ["status", "claim_until"]
    )


def downgrade() -> None:
    op.drop_table("notification_outbox")
    op.drop_column("users", "unreachable_at")
    op.drop_column("users", "reminders_enabled")
