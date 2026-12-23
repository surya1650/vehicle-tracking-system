"""Watchlist matching and alert triage."""

from datetime import datetime, timezone
from uuid import UUID, uuid5

from fastapi import HTTPException
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from backend.models import Alert, Event, VehicleSession, WatchlistEntry
from backend.movements import audit, ensure_vehicle, lock
from backend.schemas import AlertOut, WatchlistIn, WatchlistOut

# Characters that OCR commonly swaps on number plates.
CONFUSED, CANONICAL = "OQDIZSGB", "00012568"
FOLD = str.maketrans(CONFUSED, CANONICAL)


def screen_event(db: Session, event: Event) -> None:
    """Create, update, or withdraw the watchlist alert for one event.

    A confirmed registration that equals a listed one is a hit. An unverified read, or an automatic read
    that differs only by characters OCR confuses, is a possible hit that a person has to check.
    """
    alert_id = uuid5(event.event_uuid, "watchlist")
    alert = db.get(Alert, alert_id)
    plate = event.registration_number or event.plate_number
    match = None
    if plate:
        exact = WatchlistEntry.registration_number == plate
        rule = exact if event.verification_status == "VERIFIED" else or_(
            exact, func.translate(WatchlistEntry.registration_number, CONFUSED, CANONICAL) == plate.translate(FOLD),
        )
        match = db.scalar(
            select(WatchlistEntry)
            .where(rule, or_(WatchlistEntry.expires_at.is_(None), WatchlistEntry.expires_at > event.timestamp))
            .order_by(case((exact, 0), else_=1), WatchlistEntry.level, WatchlistEntry.registration_number).limit(1)
        )
    if match is None:
        # Keep an earlier alert when only the watchlist changed. Withdraw it when the plate was misread.
        if alert is not None and alert.registration_number != plate:
            db.delete(alert)
        return
    confirmed = event.registration_number == match.registration_number
    kind = "WATCHLIST_HIT" if confirmed else "WATCHLIST_POSSIBLE"
    if alert is None:
        alert = Alert(id=alert_id, event_uuid=event.event_uuid, timestamp=event.timestamp)
        db.add(alert)
    elif (alert.kind, alert.registration_number) != (kind, match.registration_number):
        # Reviewing a possible match does not settle a confirmed one.
        alert.acknowledged_at = alert.acknowledged_by = alert.acknowledgement_notes = None
    alert.kind = kind
    alert.registration_number = match.registration_number
    alert.severity = "CRITICAL" if confirmed and match.level == "BLOCK" else "WARNING"
    alert.detail = match.reason


def save_entry(db: Session, plate: str, source: WatchlistIn, actor: str) -> None:
    now = datetime.now(timezone.utc)
    if source.expires_at is not None and source.expires_at <= now:
        raise HTTPException(422, "The expiry must be in the future.")
    lock(db, [f"plate:{plate}"])
    ensure_vehicle(db, plate, None)
    entry = db.get(WatchlistEntry, plate)
    if entry is None:
        entry = WatchlistEntry(registration_number=plate)
        db.add(entry)
    entry.level = source.level
    entry.reason = source.reason
    entry.expires_at = source.expires_at
    entry.updated_by = actor
    entry.updated_at = now
    audit(db, actor, "watchlist_saved", registration=plate, level=source.level, reason=source.reason,
          expires_at=source.expires_at.isoformat() if source.expires_at else None)


def remove_entry(db: Session, plate: str, actor: str) -> None:
    lock(db, [f"plate:{plate}"])
    entry = db.get(WatchlistEntry, plate)
    if entry is None:
        raise HTTPException(404, "This registration is not on the watchlist.")
    audit(db, actor, "watchlist_removed", registration=plate, level=entry.level, reason=entry.reason)
    db.delete(entry)


def entries_out(db: Session, limit: int, offset: int) -> list[WatchlistOut]:
    inside = select(VehicleSession.id).where(
        VehicleSession.registration_number == WatchlistEntry.registration_number,
        VehicleSession.status == "INSIDE",
    ).exists()
    now = datetime.now(timezone.utc)
    rows = db.execute(select(WatchlistEntry, inside)
                      .order_by(WatchlistEntry.updated_at.desc(), WatchlistEntry.registration_number)
                      .limit(limit).offset(offset))
    return [WatchlistOut(
        registration_number=entry.registration_number, level=entry.level, reason=entry.reason,
        expires_at=entry.expires_at, updated_by=entry.updated_by, updated_at=entry.updated_at,
        active=entry.expires_at is None or entry.expires_at > now, inside=present,
    ) for entry, present in rows]


def alerts_out(db: Session, status: str | None, severity: str | None, limit: int, offset: int,
               show_detail: bool, alert_id: UUID | None = None) -> list[AlertOut]:
    query = select(Alert, Event).join(Event, Event.event_uuid == Alert.event_uuid)
    if alert_id:
        query = query.where(Alert.id == alert_id)
    if status:
        query = query.where(Alert.acknowledged_at.is_(None) if status == "open"
                            else Alert.acknowledged_at.is_not(None))
    if severity:
        query = query.where(Alert.severity == severity)
    if status == "open":
        query = query.order_by(case({"CRITICAL": 0, "WARNING": 1}, value=Alert.severity, else_=2))
    query = query.order_by(Alert.timestamp.desc(), Alert.id).limit(limit).offset(offset)
    hidden = {} if show_detail else {"detail": None, "acknowledgement_notes": None}
    return [AlertOut(
        **{field: getattr(alert, field) for field in AlertOut.model_fields
           if field not in {"camera_id", "gate_id", "direction"}},
        camera_id=event.camera_id, gate_id=event.gate_id, direction=event.direction,
    ).model_copy(update=hidden) for alert, event in db.execute(query)]


def acknowledge(db: Session, alert_id: UUID, notes: str, actor: str) -> None:
    alert = db.get(Alert, alert_id, with_for_update=True)
    if alert is None:
        raise HTTPException(404, "Alert not found. The movement may have been corrected.")
    if alert.acknowledged_at is not None:
        raise HTTPException(409, f"Already acknowledged by {alert.acknowledged_by}.")
    alert.acknowledged_at = datetime.now(timezone.utc)
    alert.acknowledged_by = actor
    alert.acknowledgement_notes = notes
    audit(db, actor, "alert_acknowledged", alert_id=str(alert_id), kind=alert.kind,
          registration=alert.registration_number, notes=notes)
