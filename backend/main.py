import json
import logging
import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, StringConstraints, TypeAdapter
from sqlalchemy import Select, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend.auth import PASSWORDS, issue, signing_key, subject, unauthorized
from backend.crossings import crossing_report, crossings_for_day, review_crossing, save_crossing
from backend.database import make_sessions
from backend.models import Camera, Event, Gate, Snapshot, User, Vehicle
from backend.exports import movement_csv
from backend.movements import audit, save_event, verify_event
from backend.queries import camera_out, event_detail, events_out, profile_out, sessions_out, summary, vehicle_route
from backend.sample_journey import JourneyCamera, journey_details, journey_file
from backend.schemas import (
    AcknowledgeIn, AlertOut, CameraIn, CameraOut, CrossingIn, CrossingOut, CrossingReview, DiscoveredCamera,
    EventDetail, EventDirection, EventIn, EventOut,
    Heartbeat, Identifier, Login, ParkingIn, Plate, RegistryCheckIn, SessionOut, SourceBinding, ToggleIn, Token,
    SOURCE_BINDING_PATTERN, VehicleProfileIn, VehicleProfileOut, VehicleRoute, VerifyIn,
    WatchlistIn, WatchlistOut,
)
from backend.site_records import save_parking, save_profile
from backend.throttle import SignInThrottle
from backend.watchlist import acknowledge, alerts_out, entries_out, remove_entry, save_entry, screen_event

logger = logging.getLogger("uvicorn.error")
CONTENT_POLICY = "; ".join((
    "default-src 'self'", "img-src 'self' blob: data:", "style-src 'self' 'unsafe-inline'",
    "object-src 'none'", "base-uri 'none'", "form-action 'self'", "frame-ancestors 'none'",
))


def create_app() -> FastAPI:
    sessions = make_sessions()
    key = signing_key()
    zone = ZoneInfo(os.environ.get("SITE_TIMEZONE", "Asia/Kolkata"))
    overstay = timedelta(hours=float(os.environ.get("SITE_OVERSTAY_HOURS", "12")))
    if overstay <= timedelta(0):
        raise RuntimeError("SITE_OVERSTAY_HOURS must be greater than zero.")
    throttle = SignInThrottle()
    evidence = Path(os.environ.get("ANPR_EVIDENCE", "data/snapshots")).resolve()
    live = Path(os.environ.get("ANPR_LIVE", "data/live")).resolve()
    source_inventory = Path(os.environ.get("ANPR_CAMERA_SOURCES", "data/camera_sources")) / "bindings.json"
    camera_config = Path(os.environ.get("ANPR_CAMERA_CONFIG", ".env"))
    sample = Path(os.environ.get("ANPR_SAMPLE_PLAYBACK", "data/supervisely/playback"))
    journey = Path(os.environ.get("ANPR_JOURNEY_PLAYBACK", "data/replays/gate-monitor-15-vehicle-ocr")).resolve()
    source_bindings = TypeAdapter(list[SourceBinding])
    dummy_hash = PASSWORDS.hash("unused-verification-timing-placeholder")
    app = FastAPI(title="Vehicle Tracking API", version="1.0", docs_url="/docs")
    bearer = HTTPBearer(auto_error=False)

    def get_db():
        with sessions() as db:
            yield db

    Db = Annotated[Session, Depends(get_db)]

    def current_user(db: Db, auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> User:
        if auth is None:
            raise unauthorized()
        user = db.get(User, subject(auth.credentials, key))
        if user is None or not user.enabled:
            raise unauthorized()
        return user

    def require(*roles):
        def allowed(user: Annotated[User, Depends(current_user)]) -> User:
            if user.role not in roles:
                raise HTTPException(403, "Insufficient permissions.")
            return user
        return allowed

    Reader = Annotated[User, Depends(require("VIEWER", "OPERATOR", "ADMIN"))]
    Operator = Annotated[User, Depends(require("OPERATOR", "ADMIN"))]
    Admin = Annotated[User, Depends(require("ADMIN"))]
    Writer = Annotated[User, Depends(require("INGEST", "ADMIN"))]
    CameraReader = Annotated[User, Depends(require("VIEWER", "OPERATOR", "ADMIN", "INGEST"))]
    Limit = Annotated[int, Query(ge=1, le=200)]
    Offset = Annotated[int, Query(ge=0)]

    @app.middleware("http")
    async def trace(request: Request, call_next):
        request_id = str(uuid4())
        started = perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        if request.scope["path"] != "/docs":  # The generated API docs load their viewer from a CDN.
            response.headers["Content-Security-Policy"] = CONTENT_POLICY
        if request.scope["path"].startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        route = request.scope.get("route")
        logger.info(json.dumps({
            "request_id": request_id, "method": request.method,
            "route": getattr(route, "path", "unknown"), "status": response.status_code,
            "ms": round((perf_counter() - started) * 1000, 2),
        }))
        return response

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request, exc):
        logger.error("database_error %s", type(exc).__name__)
        if isinstance(exc, OperationalError):
            return JSONResponse({"detail": "Database unavailable."}, status_code=503)
        if isinstance(exc, IntegrityError):
            return JSONResponse({"detail": "The record conflicts with existing data."}, status_code=409)
        return JSONResponse({"detail": "Database request failed."}, status_code=500)

    @app.get("/health")
    def health(db: Db):
        db.execute(select(Camera.id).limit(1))
        return {"status": "ok"}

    @app.post("/api/v1/auth/login", response_model=Token)
    def login(body: Login, db: Db, request: Request):
        attempt = (request.client.host if request.client else "", body.username)
        wait = throttle.retry_after(attempt)
        if wait:
            raise HTTPException(429, "Too many failed sign-ins. Try again later.", headers={"Retry-After": str(wait)})
        user = db.get(User, body.username)
        ok = PASSWORDS.verify(body.password, user.password_hash if user else dummy_hash)
        if not user or not user.enabled or not ok:
            throttle.fail(attempt)
            if user:
                audit(db, user.username, "sign_in_failed", client=attempt[0])
                db.commit()
            raise unauthorized()
        throttle.clear(attempt)
        audit(db, user.username, "sign_in")
        db.commit()
        return Token(access_token=issue(user.username, key, user.role), role=user.role, username=user.username)

    @app.get("/api/v1/cameras", response_model=list[CameraOut])
    def cameras(db: Db, _user: CameraReader, limit: Limit = 100, offset: Offset = 0):
        return [camera_out(row) for row in db.scalars(
            select(Camera).order_by(Camera.id).limit(limit).offset(offset)
        )]

    @app.get("/api/v1/cameras/discovery/sources", response_model=list[DiscoveredCamera])
    def discovered_cameras(db: Db, _user: Admin):
        bindings = set()
        try:
            with camera_config.open(encoding="utf-8-sig") as stream:
                bindings.update(name for name, value in dotenv_values(stream=stream, interpolate=False).items()
                                if value and value.strip() and re.fullmatch(SOURCE_BINDING_PATTERN, name))
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            raise HTTPException(503, "The local camera source settings could not be read.") from None
        try:
            bindings.update(source_bindings.validate_json(source_inventory.read_bytes()))
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            raise HTTPException(503, "The camera source inventory is unavailable.") from None
        if not bindings:
            return []
        registered = db.execute(select(Camera.id, Camera.source_binding).order_by(Camera.id)).all()
        by_id = {camera_id for camera_id, _ in registered}
        by_binding = {binding: camera_id for camera_id, binding in reversed(registered)}
        discovered = []
        for binding in sorted(bindings):
            camera_id = binding.removeprefix("CAMERA_SOURCE_").lower()
            if camera_id.startswith("_"):
                camera_id = f"camera-{camera_id}"
            registered_as = by_binding.get(binding)
            if registered_as is None and camera_id in by_id:
                base = camera_id
                suffix = 2
                while camera_id in by_id:
                    camera_id = f"{base}-{suffix}"
                    suffix += 1
            discovered.append(DiscoveredCamera(
                id=camera_id, source_binding=binding, registered_as=registered_as,
            ))
        return discovered

    @app.get("/api/v1/cameras/{camera_id}", response_model=CameraOut)
    def get_camera(camera_id: Identifier, db: Db, _user: CameraReader):
        camera = db.get(Camera, camera_id)
        if camera is None:
            raise HTTPException(404, "Camera not found.")
        return camera_out(camera)

    @app.put("/api/v1/cameras/{camera_id}", response_model=CameraOut)
    def put_camera(camera_id: Identifier, body: CameraIn, db: Db, actor: Admin):
        if body.id != camera_id:
            raise HTTPException(422, "Camera identifier must match the path.")
        db.execute(insert(Gate).values(id=body.gate_id, name=body.gate_name or body.gate_id)
                   .on_conflict_do_nothing(index_elements=[Gate.id]))
        values = body.model_dump(mode="json", exclude={"gate_name"})
        if "area" not in body.model_fields_set:
            values.pop("area")
        db.execute(insert(Camera).values(**values).on_conflict_do_update(
            index_elements=[Camera.id], set_={key: value for key, value in values.items() if key != "id"},
        ))
        audit(db, actor.username, "camera_configured", camera_id=camera_id)
        db.commit()
        return camera_out(db.get(Camera, camera_id))

    @app.post("/api/v1/cameras/{camera_id}/heartbeat", response_model=CameraOut)
    def camera_heartbeat(camera_id: Identifier, body: Heartbeat, db: Db, _user: Writer):
        camera = db.get(Camera, camera_id)
        if camera is None:
            raise HTTPException(404, "Camera not found.")
        camera.last_seen = datetime.now(timezone.utc)
        camera.stream_state = body.state
        db.commit()
        return camera_out(camera)

    def file_image(root: Path, name: str) -> FileResponse:
        path = (root / name).resolve()
        if path.parent != root or not path.is_file():
            raise HTTPException(404, "Image unavailable.")
        return FileResponse(path, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/cameras/{camera_id}/image")
    def camera_image(camera_id: Identifier, db: Db, _user: Reader):
        camera = db.get(Camera, camera_id)
        if camera is None or not camera.enabled:
            raise HTTPException(404, "Camera unavailable.")
        return file_image(live, f"{camera_id}.jpg")

    @app.get("/api/v1/cameras/{camera_id}/live")
    def camera_live(camera_id: Identifier, db: Db, _user: Reader):
        camera = db.get(Camera, camera_id)
        path = (live / f"{camera_id}.json").resolve()
        if camera is None or not camera.enabled or path.parent != live or not path.is_file():
            raise HTTPException(404, "Camera preview unavailable.")
        return JSONResponse(json.loads(path.read_text(encoding="utf-8")),
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/samples/highway")
    def highway_sample(_user: Reader):
        manifest = sample / "highway.json"
        if not manifest.is_file() or not (sample / "supervisely-highway.mp4").is_file():
            raise HTTPException(404, "The Supervisely sample has not been imported on this host.")
        return FileResponse(manifest, media_type="application/json")

    @app.get("/api/v1/samples/highway/video")
    def highway_sample_video():
        video = sample / "supervisely-highway.mp4"
        if not video.is_file():
            raise HTTPException(404, "The Supervisely sample video is unavailable.")
        return FileResponse(video, media_type="video/mp4")

    @app.get("/api/v1/samples/journey")
    def sample_journey(_user: Reader):
        return journey_details(journey)

    @app.get("/api/v1/samples/journey/{camera_id}/video/{version}")
    def sample_journey_video(camera_id: JourneyCamera, version: Literal["input", "annotated"]):
        return FileResponse(journey_file(journey, camera_id, f"{version}.mp4"), media_type="video/mp4")

    @app.get("/api/v1/samples/journey/{camera_id}/plates/{vehicle_id}")
    def sample_journey_plate(camera_id: JourneyCamera,
                             vehicle_id: Annotated[str, StringConstraints(pattern=r"^SIM-[0-9]{3}$")], _user: Reader):
        filename = f"{camera_id}-{vehicle_id}.png"
        return FileResponse(journey_file(journey, "plate-crops", filename), media_type="image/png")

    @app.post("/api/v1/events", response_model=EventOut, status_code=201)
    def post_event(body: EventIn, db: Db, actor: Writer, response: Response):
        event, created = save_event(db, body, actor.username)
        if created:
            screen_event(db, event)
        db.commit()
        if not created:
            response.status_code = 200
        return events_out(db, [event])[0]

    @app.post("/api/v1/events/toggle", response_model=EventOut, status_code=201)
    def toggle(body: ToggleIn, db: Db, actor: Operator, response: Response):
        event, created = save_event(db, body, actor.username)
        if created:
            screen_event(db, event)
        db.commit()
        if not created:
            response.status_code = 200
        return events_out(db, [event])[0]

    @app.post("/api/v1/events/manual-verify", response_model=EventDetail)
    def manual_verify(body: VerifyIn, db: Db, actor: Operator):
        event = verify_event(db, body, actor.username)
        screen_event(db, event)
        db.commit()
        return event_detail(db, event)

    def event_filter(
        plate: Annotated[str, Query(max_length=24)] = "",
        gate: Identifier | None = None, camera: Identifier | None = None, direction: EventDirection | None = None,
        verification: Literal["AUTO", "PENDING", "VERIFIED"] | None = None,
        since: AwareDatetime | None = None, until: AwareDatetime | None = None,
    ):
        if since and until and since >= until:
            raise HTTPException(422, "Start time must precede end time.")
        query = select(Event)
        if plate:
            query = query.where(or_(
                Event.registration_number.contains(plate.upper(), autoescape=True),
                Event.plate_number.contains(plate.upper(), autoescape=True),
            ))
        for value, field in ((gate, Event.gate_id), (camera, Event.camera_id),
                             (direction, Event.direction),
                             (verification, Event.verification_status)):
            if value:
                query = query.where(field == value)
        if since:
            query = query.where(Event.timestamp >= since)
        if until:
            query = query.where(Event.timestamp < until)
        return query.order_by(Event.timestamp.desc(), Event.event_uuid)

    EventQuery = Annotated[Select, Depends(event_filter)]

    @app.get("/api/v1/events", response_model=list[EventOut])
    @app.get("/api/v1/vehicles/history", response_model=list[EventOut])
    def event_list(db: Db, _user: Reader, query: EventQuery, limit: Limit = 50, offset: Offset = 0):
        return events_out(db, list(db.scalars(query.limit(limit).offset(offset))))

    @app.get("/api/v1/events/export.csv")
    def export_events(db: Db, actor: Operator, query: EventQuery, request: Request):
        audit(db, actor.username, "movements_exported", filters=dict(request.query_params))
        db.commit()
        name = f"movements-{datetime.now(zone):%Y%m%d-%H%M%S}.csv"
        return StreamingResponse(movement_csv(sessions, query, zone), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.get("/api/v1/events/{event_id}", response_model=EventDetail)
    def get_event(event_id: UUID, db: Db, _user: Reader):
        event = db.get(Event, event_id)
        if event is None:
            raise HTTPException(404, "Event not found.")
        return event_detail(db, event)

    @app.get("/api/v1/events/{event_id}/evidence/{kind}")
    def event_image(event_id: UUID, kind: Literal["vehicle", "plate"], db: Db, _user: Reader):
        image = db.scalar(select(Snapshot).where(Snapshot.event_uuid == event_id, Snapshot.kind == kind))
        if image is None:
            raise HTTPException(404, "Image unavailable.")
        return file_image(evidence, image.path)

    @app.get("/api/v1/vehicles/inside", response_model=list[SessionOut])
    def vehicles_inside(db: Db, _user: Reader, limit: Limit = 50, offset: Offset = 0):
        return sessions_out(db, True, limit, offset)

    @app.get("/api/v1/vehicles/sessions", response_model=list[SessionOut])
    def vehicle_sessions(db: Db, _user: Reader, limit: Limit = 50, offset: Offset = 0):
        return sessions_out(db, False, limit, offset)

    @app.get("/api/v1/vehicles/{plate_number}/route", response_model=VehicleRoute)
    def route(plate_number: Plate, db: Db, user: Reader, limit: Limit = 50):
        record = db.get(Vehicle, plate_number)
        if record is None:
            raise HTTPException(404, "Vehicle not found.")
        return vehicle_route(db, record, limit, datetime.now(zone), user.role == "ADMIN")

    @app.get("/api/v1/vehicles/{plate_number}/visits", response_model=list[SessionOut])
    def visits(plate_number: Plate, db: Db, _user: Reader, limit: Limit = 50, offset: Offset = 0):
        return sessions_out(db, False, limit, offset, plate=plate_number)

    @app.patch("/api/v1/vehicles/{plate_number}/profile", response_model=VehicleProfileOut)
    def update_profile(plate_number: Plate, body: VehicleProfileIn, db: Db, actor: Admin):
        record = save_profile(db, plate_number, body.model_dump(exclude_unset=True), actor.username)
        db.commit()
        return profile_out(record, show_owner=True)

    @app.post("/api/v1/vehicles/{plate_number}/registry-check", response_model=VehicleProfileOut)
    def record_registry_check(plate_number: Plate, body: RegistryCheckIn, db: Db, actor: Admin):
        if body.registration_number != plate_number:
            raise HTTPException(422, "The registration on the official record must match the searched vehicle.")
        record = save_profile(
            db, plate_number, body.details.model_dump(exclude_unset=True), actor.username,
            service=body.service, checked_at=body.checked_at,
        )
        db.commit()
        return profile_out(record, show_owner=True)

    @app.put("/api/v1/vehicles/{plate_number}/parking", status_code=204)
    def update_parking(plate_number: Plate, body: ParkingIn, db: Db, actor: Operator):
        save_parking(db, plate_number, body, actor.username)
        db.commit()

    @app.get("/api/v1/vehicles/{plate_number}", response_model=list[EventOut])
    def vehicle(plate_number: Plate, db: Db, _user: Reader, limit: Limit = 50, offset: Offset = 0):
        if db.get(Vehicle, plate_number) is None:
            raise HTTPException(404, "Vehicle not found.")
        events = db.scalars(select(Event).where(Event.registration_number == plate_number)
                            .order_by(Event.timestamp.desc(), Event.event_uuid).limit(limit).offset(offset))
        return events_out(db, list(events))

    @app.get("/api/v1/dashboard/summary")
    def overview(db: Db, _user: Reader, day: date | None = None):
        report_day = day or datetime.now(zone).date()
        if report_day < date.min + timedelta(days=6) or report_day == date.max:
            raise HTTPException(422, "Choose a date with a complete seven-day reporting window.")
        return summary(db, report_day, zone, overstay)

    @app.post("/api/v1/crossings", response_model=CrossingOut, status_code=201)
    def post_crossing(body: CrossingIn, db: Db, _user: Writer, response: Response):
        crossing, created, recognized = save_crossing(db, body)
        db.commit()
        if not created:
            response.status_code = 200
        return CrossingOut.model_validate(crossing).model_copy(update={"recognition_event": recognized})

    @app.get("/api/v1/crossings/report")
    def gate_counts(db: Db, _user: Reader, day: date | None = None, gate: Identifier | None = None):
        return crossing_report(db, day or datetime.now(zone).date(), zone, gate)

    @app.get("/api/v1/crossings", response_model=list[CrossingOut])
    def gate_crossings(db: Db, _user: Reader, day: date | None = None, gate: Identifier | None = None,
                       direction: Literal["IN", "OUT"] | None = None,
                       vehicle_type: Literal["car", "motorcycle", "bus", "truck", "unknown"] | None = None,
                       include_excluded: bool = False, limit: Limit = 50, offset: Offset = 0):
        return crossings_for_day(db, day or datetime.now(zone).date(), zone, gate, direction,
                                 vehicle_type, include_excluded, limit, offset)

    @app.put("/api/v1/crossings/{event_id}/review", status_code=204)
    def review_gate_crossing(event_id: UUID, body: CrossingReview, db: Db, actor: Operator):
        review_crossing(db, event_id, body, actor.username)
        db.commit()

    @app.get("/api/v1/alerts", response_model=list[AlertOut])
    def alerts(db: Db, user: Reader, status: Literal["open", "acknowledged"] | None = None,
               severity: Literal["CRITICAL", "WARNING", "NOTICE"] | None = None,
               limit: Limit = 50, offset: Offset = 0):
        return alerts_out(db, status, severity, limit, offset, user.role != "VIEWER")

    @app.post("/api/v1/alerts/{alert_id}/acknowledge", response_model=AlertOut)
    def acknowledge_alert(alert_id: UUID, body: AcknowledgeIn, db: Db, actor: Operator):
        acknowledge(db, alert_id, body.notes, actor.username)
        db.commit()
        return alerts_out(db, None, None, 1, 0, True, alert_id)[0]

    @app.get("/api/v1/watchlist", response_model=list[WatchlistOut])
    def watchlist(db: Db, _user: Operator, limit: Limit = 50, offset: Offset = 0):
        return entries_out(db, limit, offset)

    @app.put("/api/v1/watchlist/{plate_number}", status_code=204)
    def put_watchlist(plate_number: Plate, body: WatchlistIn, db: Db, actor: Operator):
        save_entry(db, plate_number, body, actor.username)
        db.commit()

    @app.delete("/api/v1/watchlist/{plate_number}", status_code=204)
    def delete_watchlist(plate_number: Plate, db: Db, actor: Operator):
        remove_entry(db, plate_number, actor.username)
        db.commit()

    @app.get("/api/v1/audit")
    def audit_records(db: Db, _user: Admin, limit: Limit = 50, offset: Offset = 0):
        from backend.models import AuditLog

        return [
            {"actor": item.actor, "action": item.action, "details": item.details,
             "timestamp": item.timestamp}
            for item in db.scalars(select(AuditLog).order_by(AuditLog.id.desc())
                                   .limit(limit).offset(offset))
        ]

    frontend = Path(os.environ.get("FRONTEND_DIST", "frontend/dist"))
    if (frontend / "index.html").is_file():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="dashboard")
    return app
