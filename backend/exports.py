"""Streamed CSV export of the movement ledger."""

import csv
import io
from collections.abc import Iterator
from zoneinfo import ZoneInfo

from sqlalchemy import Select
from sqlalchemy.orm import Session, sessionmaker

COLUMNS = ("event_uuid", "timestamp", "registration_number", "plate_number", "direction", "gate_id", "camera_id",
           "vehicle_type", "verification_status", "ocr_confidence", "plate_confidence", "reason")


def cell(value) -> str:
    text = "" if value is None else str(value)
    # Spreadsheets evaluate text that starts with these characters.
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def movement_csv(sessions: sessionmaker[Session], query: Select, zone: ZoneInfo) -> Iterator[str]:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    with sessions() as db:
        for index, event in enumerate(db.scalars(query.execution_options(yield_per=500)), start=1):
            writer.writerow([cell(event.timestamp.astimezone(zone).isoformat() if name == "timestamp"
                                  else getattr(event, name)) for name in COLUMNS])
            if index % 500 == 0:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
    yield buffer.getvalue()
