"""Allow a separate noon reminder for each daily period."""

from alembic import op

revision = "0007_noon_reminder"
down_revision = "0006_notifications"
branch_labels = None
depends_on = None

TABLE = "notification_outbox"
CHECK = "notification_kind"
EXISTING_KINDS = "'DAILY', 'WEEKLY', 'MONTHLY', 'START', 'FINAL', 'CANCEL'"


def upgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.create_check_constraint(CHECK, TABLE, f"kind IN ({EXISTING_KINDS}, 'NOON')")


def downgrade() -> None:
    op.execute("DELETE FROM notification_outbox WHERE kind = 'NOON'")
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.create_check_constraint(CHECK, TABLE, f"kind IN ({EXISTING_KINDS})")
