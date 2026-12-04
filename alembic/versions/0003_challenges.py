"""Add persistent challenge drafts and activities."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_challenges"
down_revision = "0002_user_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "challenges",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("owner_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("code", sa.Text()),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("start_date", sa.Date()),
        sa.Column("end_date", sa.Date()),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column("capacity", sa.Integer()),
        sa.Column(
            "status",
            sa.Enum(
                "DRAFT",
                "PUBLISHED",
                "CANCELLED",
                name="challenge_status",
                native_enum=False,
                create_constraint=True,
            ),
            server_default="DRAFT",
            nullable=False,
        ),
        sa.Column("password_hash", sa.Text()),
        sa.Column("password_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("code", name="uq_challenges_code"),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 80", name="ck_challenges_name"),
        sa.CheckConstraint("char_length(description) <= 1000", name="ck_challenges_description"),
        sa.CheckConstraint("capacity BETWEEN 1 AND 500", name="ck_challenges_capacity"),
        sa.CheckConstraint("end_date - start_date BETWEEN 0 AND 365", name="ck_challenges_dates"),
        sa.CheckConstraint("password_version >= 0", name="ck_challenges_password_version"),
        sa.CheckConstraint(
            "status = 'DRAFT' OR (start_date IS NOT NULL AND end_date IS NOT NULL "
            "AND capacity IS NOT NULL AND code IS NOT NULL AND password_hash IS NOT NULL "
            "AND password_version > 0 AND published_at IS NOT NULL)",
            name="ck_challenges_publication",
        ),
        sa.CheckConstraint(
            "(status = 'CANCELLED') = (cancelled_at IS NOT NULL)",
            name="ck_challenges_cancelled_at",
        ),
    )
    op.create_index("ix_challenges_owner", "challenges", ["owner_id", "id"])
    op.create_index("ix_challenges_status_start_date", "challenges", ["status", "start_date"])
    op.create_table(
        "activities",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("challenge_id", sa.BigInteger(), sa.ForeignKey("challenges.id"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("normalized_name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.Column(
            "frequency",
            sa.Enum(
                "DAILY",
                "WEEKLY",
                name="activity_frequency",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("target", sa.Integer(), nullable=False),
        sa.Column("quick_amounts", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.UniqueConstraint(
            "challenge_id", "normalized_name", name="uq_activities_normalized_name"
        ),
        sa.CheckConstraint("char_length(name) BETWEEN 1 AND 60", name="ck_activities_name"),
        sa.CheckConstraint("char_length(description) <= 500", name="ck_activities_description"),
        sa.CheckConstraint("char_length(unit) BETWEEN 1 AND 30", name="ck_activities_unit"),
        sa.CheckConstraint("target BETWEEN 1 AND 1000000", name="ck_activities_target"),
        sa.CheckConstraint(
            "cardinality(quick_amounts) BETWEEN 1 AND 4 AND 1 <= ALL (quick_amounts) "
            "AND 1000000 >= ALL (quick_amounts) AND array_position(quick_amounts, NULL) IS NULL",
            name="ck_activities_quick_amounts",
        ),
        sa.CheckConstraint("sort_order >= 0", name="ck_activities_sort_order"),
    )


def downgrade() -> None:
    op.drop_table("activities")
    op.drop_table("challenges")
