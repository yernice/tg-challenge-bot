"""Add idempotent progress entries and soft undo."""

import sqlalchemy as sa
from alembic import op

revision = "0005_progress"
down_revision = "0004_enrollment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "progress_entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "membership_id", sa.BigInteger(), sa.ForeignKey("memberships.id"), nullable=False
        ),
        sa.Column("activity_id", sa.BigInteger(), sa.ForeignKey("activities.id"), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.UniqueConstraint("source_key", name="uq_progress_entries_source_key"),
        sa.CheckConstraint("amount BETWEEN 1 AND 1000000", name="ck_progress_entries_amount"),
        sa.CheckConstraint("undone_at >= recorded_at", name="ck_progress_entries_undo_time"),
    )
    op.create_index(
        "ix_progress_entries_member_activity_period",
        "progress_entries",
        ["membership_id", "activity_id", "period_start"],
        postgresql_where=sa.text("undone_at IS NULL"),
    )
    op.create_index(
        "ix_progress_entries_member_recorded", "progress_entries", ["membership_id", "recorded_at"]
    )


def downgrade() -> None:
    op.drop_table("progress_entries")
