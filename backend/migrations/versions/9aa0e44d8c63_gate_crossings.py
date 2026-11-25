"""Store physical gate crossings independently of plate recognition."""

import sqlalchemy as sa
from alembic import op


revision = "9aa0e44d8c63"
down_revision = "91d2bc407b12"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gate_crossings",
        sa.Column("event_uuid", sa.Uuid(), primary_key=True),
        sa.Column("camera_id", sa.String(64), sa.ForeignKey("cameras.id"), nullable=False),
        sa.Column("gate_id", sa.String(64), sa.ForeignKey("gates.id"), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("direction", sa.String(3), nullable=False),
        sa.Column("track_id", sa.Integer(), nullable=False),
        sa.Column("frame_number", sa.Integer()),
        sa.Column("vehicle_type", sa.String(20)),
        sa.Column("class_confidence", sa.Float()),
        sa.Column("detector_recorded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("excluded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint("direction IN ('IN', 'OUT')", name="gate_crossing_direction"),
    )
    op.create_index("ix_gate_crossings_gate_time", "gate_crossings", ["gate_id", "timestamp"])
    op.create_index("ix_gate_crossings_timestamp", "gate_crossings", ["timestamp"])
    op.execute("""
        INSERT INTO gate_crossings (event_uuid, camera_id, gate_id, timestamp, direction,
                                   track_id, frame_number, vehicle_type)
        SELECT event_uuid, camera_id, gate_id, timestamp, direction, track_id, frame_number, vehicle_type
        FROM vehicle_events
        WHERE track_id IS NOT NULL AND direction IN ('IN', 'OUT')
    """)


def downgrade() -> None:
    op.drop_table("gate_crossings")
