"""Fill an empty database with a simulated week of gate traffic for evaluating the dashboard."""

import argparse
import os
import random
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select

from backend.auth import PASSWORDS
from backend.database import make_sessions
from backend.models import Camera, Event, Gate, User
from backend.movements import save_event
from backend.schemas import EventIn, WatchlistIn
from backend.watchlist import save_entry, screen_event

ACTOR = "demo-seed"
GATES = {"demo_north": "Demo north gate", "demo_south": "Demo south gate"}
CAMERAS = {"demo_north_cam": "demo_north", "demo_south_cam": "demo_south"}
TYPES = ["car"] * 11 + ["motorcycle"] * 5 + ["truck"] * 3 + ["bus"]
# Relative traffic for each hour of the day.
HOURS = [1, 1, 1, 1, 1, 3, 8, 16, 24, 18, 11, 9, 9, 10, 9, 9, 11, 9, 6, 4, 3, 2, 1, 1]


def movements(rng: random.Random, now: datetime, days: int, visits: int) -> list[dict]:
    letters = "ABCDEFGHJKLMNPRSTUVWXYZ"
    fleet = [(f"{rng.choice(['KA', 'AP', 'TS', 'TN'])}{rng.randint(1, 59):02}"
              f"{''.join(rng.choices(letters, k=2))}{rng.randint(1, 9999):04}", rng.choice(TYPES))
             for _ in range(visits * 2)]
    free_from = dict.fromkeys((plate for plate, _ in fleet), now - timedelta(days=days + 1))
    rows = []
    for back in range(days, -1, -1):
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=back)
        starts = sorted(midnight + timedelta(hours=hour, seconds=rng.randrange(3600))
                        for hour in rng.choices(range(24), HOURS, k=visits))
        for entered in starts:
            options = [item for item in fleet if free_from[item[0]] < entered]
            if not options:
                continue
            plate, kind = rng.choice(options)
            left = entered + timedelta(minutes=rng.triangular(12, 560, 90))
            free_from[plate] = left
            for direction, moment in (("IN", entered), ("OUT", left)):
                if moment >= now or (direction == "OUT" and rng.random() < 0.01):
                    continue
                confidence = round(rng.uniform(0.82, 0.99), 3)
                pending = rng.random() < 0.03
                rows.append({
                    "timestamp": moment, "direction": direction, "plate_number": plate, "vehicle_type": kind,
                    "camera_id": (camera := rng.choice(list(CAMERAS))), "gate_id": CAMERAS[camera],
                    "verification_status": "PENDING" if pending else "AUTO",
                    "ocr_confidence": round(confidence * 0.6, 3) if pending else confidence,
                    "plate_confidence": confidence, "reason": "low_agreement" if pending else None,
                })
    return sorted(rows, key=lambda row: row["timestamp"])


def seed(now: datetime, days: int = 6, visits: int = 70, seed_value: int = 7) -> int:
    rng = random.Random(seed_value)
    with make_sessions().begin() as db:
        if db.scalar(select(Event.event_uuid).limit(1)) or db.scalar(select(Camera.id).limit(1)):
            raise RuntimeError("Demo data needs an empty database. This one already has cameras or movements.")
        # A disabled account owns the simulated audit entries and cannot sign in.
        db.add(User(username=ACTOR, role="OPERATOR", enabled=False, password_hash=PASSWORDS.hash(rng.randbytes(32))))
        db.add_all(Gate(id=key, name=name) for key, name in GATES.items())
        db.flush()
        db.add_all(Camera(id=key, name=f"{GATES[gate]} camera", gate_id=gate, direction="AUTO",
                          detection_threshold=0.1, stream_state="OFFLINE") for key, gate in CAMERAS.items())
        db.flush()
        rows = movements(rng, now, days, visits)
        recent = [row for row in rows if row["direction"] == "IN" and row["verification_status"] == "AUTO"][-12:]
        listed_from = recent[-8]["timestamp"] if len(recent) > 8 else None
        for index, row in enumerate(rows, start=1):
            if row["timestamp"] == listed_from:
                save_entry(db, recent[-3]["plate_number"], WatchlistIn(level="BLOCK", reason="Demo: reported stolen"), ACTOR)
                save_entry(db, recent[-8]["plate_number"], WatchlistIn(level="WATCH", reason="Demo: unpaid pass"), ACTOR)
            event, _ = save_event(db, EventIn(event_uuid=UUID(int=rng.getrandbits(128), version=4), track_id=index,
                                              frame_number=index, **row), ACTOR)
            screen_event(db, event)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=6, choices=range(0, 31), metavar="0-30")
    parser.add_argument("--visits", type=int, default=70, help="Visits per day")
    args = parser.parse_args()
    if args.visits < 1:
        parser.error("Visits must be at least one.")
    try:
        count = seed(datetime.now(ZoneInfo(os.environ.get("SITE_TIMEZONE", "Asia/Kolkata"))), args.days, args.visits)
    except RuntimeError as error:
        parser.error(str(error))
    print(f"Added {count} simulated movements. Use a separate database for real cameras.")


if __name__ == "__main__":
    main()
