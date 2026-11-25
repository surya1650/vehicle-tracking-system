"""Physical traffic counts and operator review of detector events."""

from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import extract, func, or_, select
from sqlalchemy.orm import Session

from backend.models import Camera, Event, Gate, GateCrossing
from backend.movements import CROSSING_IDENTITY_FIELDS, audit, check_crossing_identity, lock
from backend.schemas import CrossingIn, CrossingOut, CrossingReview


CATEGORIES = ("car", "motorcycle", "bus", "truck", "unknown")


def save_crossing(db: Session, source: CrossingIn) -> tuple[GateCrossing, bool, bool]:
    lock(db, [f"event:{source.event_uuid}"])
    crossing = db.get(GateCrossing, source.event_uuid)
    recognition = db.get(Event, source.event_uuid)
    if recognition is not None:
        check_crossing_identity(recognition, source)
    if crossing is None:
        camera = db.get(Camera, source.camera_id)
        if camera is None or camera.gate_id != source.gate_id or camera.direction == "TRACKING":
            raise HTTPException(422, "Use a gate camera and its configured gate for a crossing.")
        crossing = GateCrossing(**source.model_dump(), detector_recorded=True)
        db.add(crossing)
        return crossing, True, recognition is not None

    check_crossing_identity(crossing, source)
    if crossing.detector_recorded:
        fields = ("vehicle_type", "class_confidence")
        if any(getattr(crossing, field) != getattr(source, field) for field in fields):
            raise HTTPException(409, "Crossing UUID already belongs to another submission.")
    else:
        crossing.frame_number = source.frame_number
        crossing.vehicle_type = source.vehicle_type
        crossing.class_confidence = source.class_confidence
        crossing.detector_recorded = True
    return crossing, False, recognition is not None


def review_crossing(db: Session, event_id: UUID, review: CrossingReview, actor: str) -> None:
    lock(db, [f"event:{event_id}"])
    crossing = db.get(GateCrossing, event_id)
    if crossing is None:
        raise HTTPException(404, "Crossing not found.")
    if crossing.excluded != review.excluded:
        crossing.excluded = review.excluded
        audit(db, actor, "crossing_reviewed", event_uuid=str(event_id), excluded=review.excluded,
              notes=review.notes)


def day_filter(day: date, zone: ZoneInfo, gate: str | None) -> list:
    if day == date.max:
        raise HTTPException(422, "Choose an earlier report date.")
    rules = [GateCrossing.timestamp >= datetime.combine(day, time.min, zone),
             GateCrossing.timestamp < datetime.combine(day + timedelta(days=1), time.min, zone)]
    if gate:
        rules.append(GateCrossing.gate_id == gate)
    return rules


def crossing_report(db: Session, day: date, zone: ZoneInfo, gate: str | None) -> dict:
    hour = extract("hour", func.timezone(zone.key, GateCrossing.timestamp))
    rows = db.execute(
        select(hour, GateCrossing.direction, GateCrossing.vehicle_type, func.count())
        .where(*day_filter(day, zone, gate), GateCrossing.excluded.is_(False))
        .group_by(hour, GateCrossing.direction, GateCrossing.vehicle_type)
    )
    hourly = [{"label": f"{index:02}:00", "entries": 0, "exits": 0} for index in range(24)]
    categories = {category: {"vehicle_type": category, "entries": 0, "exits": 0} for category in CATEGORIES}
    for index, direction, vehicle_type, count in rows:
        field = "entries" if direction == "IN" else "exits"
        hourly[int(index)][field] += count
        categories[vehicle_type or "unknown"][field] += count
    gates = db.execute(select(Gate.id, Gate.name).order_by(Gate.name, Gate.id))
    return {"date": day, "timezone": zone.key,
            "gates": [{"id": gate_id, "name": name} for gate_id, name in gates],
            "entries": sum(row["entries"] for row in hourly), "exits": sum(row["exits"] for row in hourly),
            "hourly": hourly, "categories": list(categories.values())}


def crossings_for_day(db: Session, day: date, zone: ZoneInfo, gate: str | None, direction: str | None,
                      vehicle_type: str | None, include_excluded: bool, limit: int, offset: int) -> list[CrossingOut]:
    rules = day_filter(day, zone, gate)
    if direction:
        rules.append(GateCrossing.direction == direction)
    if vehicle_type:
        rules.append(GateCrossing.vehicle_type == (None if vehicle_type == "unknown" else vehicle_type))
    if not include_excluded:
        rules.append(GateCrossing.excluded.is_(False))
    recognition = select(Event.event_uuid).where(
        Event.event_uuid == GateCrossing.event_uuid,
        *(getattr(Event, field) == getattr(GateCrossing, field) for field in CROSSING_IDENTITY_FIELDS),
        or_(Event.frame_number.is_(None), GateCrossing.frame_number.is_(None),
            Event.frame_number == GateCrossing.frame_number),
    ).exists()
    rows = db.execute(select(GateCrossing, recognition).where(*rules)
                      .order_by(GateCrossing.timestamp.desc(), GateCrossing.event_uuid.desc())
                      .limit(limit).offset(offset))
    return [CrossingOut.model_validate(row).model_copy(update={"recognition_event": linked}) for row, linked in rows]
