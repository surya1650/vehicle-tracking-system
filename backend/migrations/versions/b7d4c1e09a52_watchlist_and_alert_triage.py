"""Add the watchlist and make alerts reviewable."""

import sqlalchemy as sa
from alembic import op


revision = "b7d4c1e09a52"
down_revision = "9aa0e44d8c63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "watchlist",
        sa.Column("registration_number", sa.String(24),
                  sa.ForeignKey("vehicles.registration_number"), primary_key=True),
        sa.Column("level", sa.String(8), nullable=False),
        sa.Column("reason", sa.String(120), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("updated_by", sa.String(64), sa.ForeignKey("users.username"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("level IN ('BLOCK', 'WATCH')", name="watchlist_level"),
    )
    op.add_column("alerts", sa.Column("severity", sa.String(8), server_default="NOTICE", nullable=False))
    op.add_column("alerts", sa.Column("detail", sa.String(120)))
    op.add_column("alerts", sa.Column("acknowledged_at", sa.DateTime(timezone=True)))
    op.add_column("alerts", sa.Column("acknowledged_by", sa.String(64), sa.ForeignKey("users.username")))
    op.add_column("alerts", sa.Column("acknowledgement_notes", sa.String(500)))
    op.create_index("ix_alerts_open", "alerts", ["severity", "timestamp"],
                    postgresql_where=sa.text("acknowledged_at IS NULL"))


def downgrade() -> None:
    op.drop_index("ix_alerts_open", table_name="alerts")
    # Watchlist alerts share their event with movement alerts, which the older schema cannot represent.
    op.execute("DELETE FROM alerts WHERE kind LIKE 'WATCHLIST%'")
    for column in ("acknowledgement_notes", "acknowledged_by", "acknowledged_at", "detail", "severity"):
        op.drop_column("alerts", column)
    op.drop_table("watchlist")
