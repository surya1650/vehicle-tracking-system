import random
from collections import defaultdict
from datetime import datetime, timezone

from backend.demo import movements
from backend.schemas import EventIn


def test_demo_movements_are_valid_ordered_and_repeatable():
    now = datetime(2026, 5, 4, 12, tzinfo=timezone.utc)
    rows = movements(random.Random(1), now, days=2, visits=30)
    assert rows == movements(random.Random(1), now, days=2, visits=30)
    assert rows and all(row["timestamp"] < now for row in rows)
    history = defaultdict(list)
    for index, row in enumerate(rows):
        EventIn(event_uuid=f"00000000-0000-4000-8000-{index:012}", **row)
        history[row["plate_number"]].append(row["direction"])
    # A few exits are deliberately missing. An exit never precedes its entry.
    assert all(directions[0] == "IN" and ("OUT", "OUT") not in zip(directions, directions[1:])
               for directions in history.values())
