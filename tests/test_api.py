from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_hex
from uuid import uuid4

import os
import pytest

URL = os.environ.get("ANPR_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Set ANPR_TEST_DATABASE_URL to a migrated PostgreSQL test DB")


@pytest.fixture
def api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from backend.auth import PASSWORDS
    from backend.database import make_sessions
    from backend.main import create_app
    from backend.models import User

    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("API_SIGNING_KEY", token_hex(32))
    monkeypatch.setenv("SITE_TIMEZONE", "Asia/Kolkata")
    monkeypatch.setenv("ANPR_EVIDENCE", str(tmp_path))
    monkeypatch.setenv("ANPR_CAMERA_SOURCES", str(tmp_path / "sources"))
    monkeypatch.setenv("ANPR_CAMERA_CONFIG", str(tmp_path / "camera-sources.env"))
    monkeypatch.setenv("ANPR_SAMPLE_PLAYBACK", str(tmp_path / "sample"))
    monkeypatch.setenv("ANPR_JOURNEY_PLAYBACK", str(tmp_path / "journey"))
    marker = token_hex(5)
    credentials = {"username": f"admin_{marker}", "password": token_hex(16)}
    viewer_credentials = {"username": f"viewer_{marker}", "password": token_hex(16)}
    with make_sessions().begin() as db:
        db.add(User(username=credentials["username"], role="ADMIN",
                    password_hash=PASSWORDS.hash(credentials["password"])))
        db.add(User(username=viewer_credentials["username"], role="VIEWER",
                    password_hash=PASSWORDS.hash(viewer_credentials["password"])))

    with TestClient(create_app()) as client:
        headers = {}
        for role, login in [("admin", credentials), ("viewer", viewer_credentials)]:
            result = client.post("/api/v1/auth/login", json=login)
            assert result.status_code == 200
            headers[role] = {"Authorization": "Bearer " + result.json()["access_token"]}
        assert client.get("/health").json() == {"status": "ok"}
        camera = {
            "id": f"cam_{marker}", "gate_id": f"gate_{marker}", "name": "Validation camera",
            "source_binding": "CAMERA_SOURCE_VALIDATION", "tripwire": [1, 2, 100, 2],
        }
        route = "/api/v1/cameras/" + camera["id"]
        assert client.put(route, json=camera, headers=headers["viewer"]).status_code == 403
        configured = client.put(route, json=camera, headers=headers["admin"])
        assert configured.status_code == 200, configured.text
        yield client, headers, camera, tmp_path


def event(camera, plate=None, direction="IN", seconds=0, status="AUTO", **kwargs):
    return {
        "event_uuid": str(uuid4()), "direction": direction, "plate_number": plate,
        "camera_id": camera["id"], "gate_id": camera["gate_id"],
        "timestamp": (datetime(2026, 3, 12, 0, 0, tzinfo=timezone.utc)
                      + timedelta(seconds=seconds)).isoformat(),
        "vehicle_type": "car", "verification_status": status, **kwargs,
    }


def test_discovered_source_ids_are_admin_only_and_omit_credentials(api, monkeypatch):
    from vision.camera import publish_sources

    client, headers, camera, path = api
    url = "/api/v1/cameras/discovery/sources"
    assert client.get(url, headers=headers["admin"]).json() == []
    binding = f"CAMERA_SOURCE_{camera['id'].upper()}"
    secret = "rtsp://worker:private-password@camera.test/live"
    monkeypatch.setenv(binding, secret)
    publish_sources(path / "sources")
    inventory = path / "sources" / "bindings.json"
    assert secret not in inventory.read_text(encoding="utf-8")
    if os.name != "nt":
        assert inventory.stat().st_mode & 0o004
    assert client.get(url, headers=headers["viewer"]).status_code == 403
    response = client.get(url, headers=headers["admin"])
    assert response.status_code == 200
    candidate = next(item for item in response.json() if item["source_binding"] == binding)
    assert candidate == {"id": camera["id"] + "-2", "source_binding": binding, "registered_as": None}

    config = dict(camera, source_binding=binding)
    assert client.put(f"/api/v1/cameras/{camera['id']}", json=config, headers=headers["admin"]).status_code == 200
    response = client.get(url, headers=headers["admin"])
    candidate = next(item for item in response.json() if item["source_binding"] == binding)
    assert candidate["registered_as"] == camera["id"]


def test_portal_discovery_reads_current_local_source_settings(api):
    client, headers, _, path = api
    url = "/api/v1/cameras/discovery/sources"
    config = path / "camera-sources.env"
    config.write_text('CAMERA_SOURCE_LOADING_TEST="rtsp://user:private@camera.test/path"\n'
                      'CAMERA_SOURCE_DISABLED_TEST=" "\nPRIVATE_TOKEN=private\n', encoding="utf-8-sig")
    response = client.get(url, headers=headers["admin"])
    assert response.status_code == 200
    assert response.json() == [{"id": "loading_test", "source_binding": "CAMERA_SOURCE_LOADING_TEST",
                                "registered_as": None}]

    config.write_text('CAMERA_SOURCE_CHANGED_TEST=rtsp://user:private@camera.test/path\n', encoding="utf-8")
    response = client.get(url, headers=headers["admin"])
    assert response.status_code == 200
    assert response.json() == [{"id": "changed_test", "source_binding": "CAMERA_SOURCE_CHANGED_TEST",
                                "registered_as": None}]


def test_highway_sample_serves_metadata_and_video_ranges(api):
    client, headers, _, path = api
    base = "/api/v1/samples/highway"
    assert client.get(base, headers=headers["viewer"]).status_code == 404
    sample = path / "sample"
    sample.mkdir()
    (sample / "highway.json").write_text('{"camera_id":"supervisely-highway"}', encoding="utf-8")
    (sample / "supervisely-highway.mp4").write_bytes(b"0123456789")
    assert client.get(base).status_code == 401
    assert client.get(base, headers=headers["viewer"]).json() == {"camera_id": "supervisely-highway"}
    clip = client.get(base + "/video", headers={"Range": "bytes=2-4"})
    assert clip.status_code == 206 and clip.content == b"234"


def test_journey_sample_serves_events_seekable_video_and_protected_plate(api):
    import json

    client, headers, _, path = api
    viewer = headers["viewer"]
    url = "/api/v1/samples/journey"
    assert client.get(url, headers=viewer).status_code == 404
    root = path / "journey"
    entry = root / "entry-gate"
    entry.mkdir(parents=True)
    manifest = {"report_date": "2026-11-24", "timezone": "Asia/Kolkata", "fps": 10, "entries": 1,
                "exits": 0, "parked_at_end": [], "cameras": [
                    {"camera_id": "entry-gate", "start_time": "2026-11-24T09:00:00+05:30", "duration_seconds": 300}
                ]}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "expected-events.csv").write_text(
        "timestamp,camera_id,event,vehicle_id,frame,bay,registration\n"
        "2026-11-24T09:00:09+05:30,entry-gate,IN,SIM-001,90,,XX12AB1201\n", encoding="utf-8",
    )
    assert client.get(url).status_code == 401
    data = client.get(url, headers=viewer).json()
    assert data["events"][0]["frame"] == 90 and data["ocr"] is None
    (root / "ocr-accuracy.json").write_text('{"exact_frames": 1}', encoding="utf-8")
    assert client.get(url, headers=viewer).json()["ocr"]["exact_frames"] == 1
    (entry / "input.mp4").write_bytes(b"0123456789")
    result = client.get(url + "/entry-gate/video/input", headers={"Range": "bytes=2-4"})
    assert result.status_code == 206 and result.content == b"234"
    assert client.get(url + "/entry-gate/video/annotated").status_code == 404
    assert client.get(url + "/entry-gate/video/manifest.json").status_code == 422
    assert client.get(url + "/unlisted/video/input").status_code == 422
    crops = root / "plate-crops"
    crops.mkdir()
    (crops / "entry-gate-SIM-001.png").write_bytes(b"sample-plate")
    plate = url + "/entry-gate/plates/SIM-001"
    assert client.get(plate).status_code == 401
    assert client.get(plate, headers=viewer).content == b"sample-plate"


def test_gate_counts_independent_of_plates_and_reviewable(api):
    client, headers, camera, _ = api
    admin, viewer = headers["admin"], headers["viewer"]
    start = "2026-03-11T18:30:00Z"  # Midnight on 12 March in the configured site timezone.
    spec = dict(camera_id=camera["id"], gate_id=camera["gate_id"], direction="IN", timestamp=start,
                track_id=7, frame_number=53, vehicle_type="car", class_confidence=0.9)
    entry = dict(spec, event_uuid=str(uuid4()))
    exit_event = dict(spec, event_uuid=str(uuid4()), direction="OUT", vehicle_type=None, class_confidence=None)
    previous_day = dict(spec, event_uuid=str(uuid4()), timestamp="2026-03-11T18:29:59.999999Z")
    url = "/api/v1/crossings"
    params = {"day": "2026-03-12", "gate": camera["gate_id"]}
    assert client.post(url, json=entry, headers=viewer).status_code == 403
    for item in (entry, exit_event, previous_day):
        result = client.post(url, json=item, headers=admin)
        assert result.status_code == 201, result.text
    retry = dict(entry, timestamp="2026-03-12T00:00:00+05:30")
    assert client.post(url, json=retry, headers=admin).status_code == 200
    assert client.post(url, json=dict(entry, direction="OUT"), headers=admin).status_code == 409
    assert client.post(url, json=dict(entry, event_uuid=str(uuid4()), gate_id="wrong"), headers=admin).status_code == 422

    report = client.get(url + "/report", params=params, headers=viewer)
    assert report.status_code == 200, report.text
    data = report.json()
    assert (data["entries"], data["exits"]) == (1, 1)
    assert data["hourly"][0] == {"label": "00:00", "entries": 1, "exits": 1}
    categories = {row["vehicle_type"]: (row["entries"], row["exits"]) for row in data["categories"]}
    assert categories["car"] == (1, 0) and categories["unknown"] == (0, 1)
    other = client.get(url + "/report", params=dict(params, gate="unknown"), headers=viewer).json()
    assert (other["entries"], other["exits"]) == (0, 0)
    rows = client.get(url, params=dict(params, direction="OUT", vehicle_type="unknown"), headers=viewer).json()
    assert [row["event_uuid"] for row in rows] == [exit_event["event_uuid"]]
    assert rows[0]["recognition_event"] is False

    pending = event(camera, None, status="PENDING", event_uuid=entry["event_uuid"], timestamp=start,
                    track_id=entry["track_id"], frame_number=entry["frame_number"], vehicle_type="truck")
    assert client.post("/api/v1/events", json=dict(pending, direction="OUT"), headers=admin).status_code == 409
    assert client.post("/api/v1/events", json=pending, headers=admin).status_code == 201
    assert client.post(url, json=entry, headers=admin).json()["recognition_event"] is True
    rows = client.get(url, params=dict(params, direction="IN"), headers=viewer).json()
    assert len(rows) == 1 and rows[0]["vehicle_type"] == "car" and rows[0]["recognition_event"]

    review = f"{url}/{entry['event_uuid']}/review"
    body = {"excluded": True, "notes": "Test false detection"}
    assert client.put(review, json=body, headers=viewer).status_code == 403
    assert client.put(review, json=body, headers=admin).status_code == 204
    assert client.post(url, json=entry, headers=admin).json()["excluded"] is True
    assert client.get(url + "/report", params=params, headers=viewer).json()["entries"] == 0
    rows = client.get(url, params=dict(params, direction="IN", include_excluded=True), headers=viewer).json()
    assert len(rows) == 1 and rows[0]["excluded"]
    assert client.put(review, json={"excluded": False, "notes": "Crossing confirmed"}, headers=admin).status_code == 204
    assert client.get(url + "/report", params=params, headers=viewer).json()["entries"] == 1


def test_legacy_recognition_crossing_can_be_enriched(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    old = event(camera, None, status="PENDING", track_id=7, frame_number=4, vehicle_type="truck")
    assert client.post("/api/v1/events", json=old, headers=auth).status_code == 201
    crossing = {key: old[key] for key in ("event_uuid", "camera_id", "gate_id", "direction", "timestamp", "track_id", "frame_number")}
    assert client.post("/api/v1/crossings", json=dict(crossing, track_id=8), headers=auth).status_code == 409
    response = client.post("/api/v1/crossings", json=dict(crossing, vehicle_type="car", class_confidence=0.81), headers=auth)
    assert response.status_code == 200, response.text
    assert response.json()["class_confidence"] == 0.81
    rows = client.get("/api/v1/crossings", params={"gate": camera["gate_id"], "day": "2026-03-12"}, headers=auth).json()
    assert len(rows) == 1 and rows[0]["vehicle_type"] == "car" and rows[0]["recognition_event"]


def test_entry_exit_reentry_and_exceptions(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    plate = "AP" + token_hex(6).upper()
    for index, direction in enumerate(("OUT", "IN", "IN", "OUT", "IN")):
        payload = event(camera, plate, direction, seconds=index * 90)
        result = client.post("/api/v1/events", json=payload, headers=auth)
        assert result.status_code == 201, result.text
    inside = client.get("/api/v1/vehicles/inside", headers=auth).json()
    assert len([row for row in inside if row["registration_number"] == plate]) == 1
    sessions = client.get("/api/v1/vehicles/sessions", headers=auth).json()
    visits = [row for row in sessions if row["registration_number"] == plate]
    assert {row["status"] for row in visits} == {"INSIDE", "EXITED", "EXCEPTION"}
    assert next(row for row in visits if row["status"] == "EXITED")["duration_seconds"] == 180
    alerts = client.get("/api/v1/alerts", headers=auth).json()
    assert {row["kind"] for row in alerts if row["registration_number"] == plate} == {
        "UNMATCHED_EXIT", "DUPLICATE_ENTRY",
    }


def test_vehicle_route_uses_ledger_order_for_matching_timestamps(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    plate = "AP" + token_hex(6).upper()
    exit_id, entry_id = sorted(str(uuid4()) for _ in range(2))
    exit_event = event(camera, plate, "OUT", event_uuid=exit_id)
    entry = event(camera, plate, event_uuid=entry_id)
    for payload in (entry, exit_event):
        response = client.post("/api/v1/events", json=payload, headers=auth)
        assert response.status_code == 201, response.text

    response = client.get(f"/api/v1/vehicles/{plate}/route", headers=auth)
    assert response.status_code == 200, response.text
    route = response.json()
    assert route["visit_status"] == "INSIDE"
    assert route["entry_event_id"] == entry_id
    assert [row["event_uuid"] for row in route["history"]] == [entry_id, exit_id]


def test_vehicle_route_cameras_and_late_verified_sighting(api):
    client, headers, camera, _ = api
    admin, viewer = headers["admin"], headers["viewer"]
    yard = dict(camera, id=camera["id"] + "_yard", name="Yard camera", direction="TRACKING")
    exit_camera = dict(camera, id=camera["id"] + "_exit", name="Exit camera", direction="EXIT")
    for config in (yard, exit_camera):
        assert client.put(f"/api/v1/cameras/{config['id']}", json=config, headers=admin).status_code == 200

    plate = "AP" + token_hex(6).upper()
    route = f"/api/v1/vehicles/{plate}/route"
    assert client.get(route, headers=viewer).status_code == 404
    assert client.get(route).status_code == 401
    entry = event(camera, plate)
    pending = event(yard, plate, "SIGHTING", seconds=240, status="PENDING")
    exit_event = event(exit_camera, plate, "OUT", seconds=660)
    for payload in (entry, pending):
        assert client.post("/api/v1/events", json=payload, headers=admin).status_code == 201
    data = client.get(route, headers=viewer).json()
    assert data["visit_status"] == "INSIDE"
    assert [row["event_uuid"] for row in data["history"]] == [entry["event_uuid"]]
    assert client.post("/api/v1/events", json=exit_event, headers=admin).status_code == 201
    response = client.post("/api/v1/events/manual-verify", headers=admin, json={
        "event_uuid": pending["event_uuid"], "plate_number": plate,
    })
    assert response.status_code == 200, response.text
    data = client.get(route, headers=viewer).json()
    assert data["visit_status"] == "EXITED"
    assert data["duration_seconds"] == 660
    assert [(row["direction"], row["camera_name"]) for row in data["history"]] == [
        ("OUT", "Exit camera"), ("SIGHTING", "Yard camera"), ("IN", camera["name"]),
    ]
    assert client.get("/api/v1/events", params={"direction": "SIGHTING", "plate": plate},
                      headers=viewer).json()[0]["verification_status"] == "VERIFIED"
    visits = client.get("/api/v1/vehicles/sessions", headers=viewer).json()
    assert [row["status"] for row in visits if row["registration_number"] == plate] == ["EXITED"]
    alerts = client.get("/api/v1/alerts", headers=viewer).json()
    assert all(row["registration_number"] != plate for row in alerts)
    for config, direction in ((yard, "IN"), (camera, "SIGHTING")):
        invalid = client.post("/api/v1/events", json=event(config, plate, direction), headers=admin)
        assert invalid.status_code == 422

    yard_only = "AP" + token_hex(6).upper()
    sighting = event(yard, yard_only, "SIGHTING")
    assert client.post("/api/v1/events", json=sighting, headers=admin).status_code == 201
    assert client.post("/api/v1/events", json=sighting, headers=admin).status_code == 200
    data = client.get(f"/api/v1/vehicles/{yard_only}/route", headers=viewer).json()
    assert data["visit_status"] == "UNKNOWN"
    assert data["history"][0]["camera_id"] == yard["id"]


def test_site_vehicle_profile_and_permissions(api):
    client, headers, camera, _ = api
    admin, viewer = headers["admin"], headers["viewer"]
    plate = "DEMO" + token_hex(5).upper()
    url = f"/api/v1/vehicles/{plate}"
    profile = {
        "owner_or_department": "Facilities Service Fleet",
        "manufacturer": "Example Motors",
        "model": "City Utility",
        "fuel_type": "Electric",
        "puc_certificate_number": "TEST-PUC-100",
        "puc_valid_until": "2026-11-10",
        "insurance_valid_until": "2027-02-03",
    }
    assert client.patch(url + "/profile", json=profile, headers=viewer).status_code == 403
    saved = client.patch(url + "/profile", json=profile, headers=admin)
    assert saved.status_code == 200, saved.text
    assert saved.headers["cache-control"] == "no-store"
    admin_route = client.get(url + "/route", headers=admin).json()
    assert admin_route["history"] == [] and admin_route["visit_status"] == "UNKNOWN"
    assert admin_route["profile"]["owner_or_department"] == profile["owner_or_department"]
    reader_route = client.get(url + "/route", headers=viewer)
    assert profile["owner_or_department"] not in reader_route.text
    assert reader_route.json()["profile"]["puc_valid_until"] == profile["puc_valid_until"]
    assert client.post("/api/v1/events", json=event(camera, plate), headers=admin).status_code == 201
    assert client.get(url + "/route", headers=viewer).json()["profile"]["vehicle_type"] == "car"
    edit = client.patch(url + "/profile", json={"color": "Silver", "puc_certificate_number": None},
                        headers=admin)
    assert edit.status_code == 200, edit.text
    assert edit.json()["manufacturer"] == profile["manufacturer"]
    assert edit.json()["puc_certificate_number"] is None
    assert client.patch(url + "/profile", json={"puc_valid_until": "bad date"}, headers=admin).status_code == 422
    audits = client.get("/api/v1/audit", headers=admin).json()
    assert any(row["action"] == "vehicle_profile_updated" and row["details"]["registration"] == plate
               for row in audits)
    assert all(profile["owner_or_department"] not in str(row) for row in audits)


def test_registry_check_updates_only_permitted_fields_and_preserves_source(api):
    client, headers, _, _ = api
    admin, viewer = headers["admin"], headers["viewer"]
    plate = "DEMO" + token_hex(5).upper()
    url = f"/api/v1/vehicles/{plate}"
    standard = {"registration_number": plate, "service": "VAHAN_RC", "details": {"manufacturer": "Example Motors"}}
    puc = {
        "registration_number": plate, "service": "PARIVAHAN_PUC",
        "checked_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        "details": {"puc_valid_until": "2027-02-03"},
    }
    assert client.post(url + "/registry-check", json=standard, headers=viewer).status_code == 403
    invalid = dict(standard, registration_number="DIFFERENT001")
    assert client.post(url + "/registry-check", json=invalid, headers=admin).status_code == 422
    wrong_fields = dict(standard, details={"owner_or_department": "Site only"})
    assert client.post(url + "/registry-check", json=wrong_fields, headers=admin).status_code == 422
    assert client.post(url + "/registry-check", json=standard, headers=admin).status_code == 200

    first = client.post(url + "/registry-check", json=puc, headers=admin)
    retry = client.post(url + "/registry-check", json=puc, headers=admin)
    assert (first.status_code, retry.status_code) == (200, 200)
    assert first.json() == retry.json()
    profile = client.get(url + "/route", headers=viewer).json()["profile"]
    assert profile["manufacturer"] == "Example Motors" and profile["puc_valid_until"] == "2027-02-03"
    assert profile["sources"]["manufacturer"]["source"] == "VAHAN_RC"
    assert profile["sources"]["puc_valid_until"]["source"] == "PARIVAHAN_PUC"
    site_edit = {"owner_or_department": "Local fleet", "puc_valid_until": None}
    assert client.patch(url + "/profile", json=site_edit, headers=admin).status_code == 200
    stale = dict(puc, details={"puc_certificate_number": "STALE-TEST", "puc_valid_until": "2028-02-03"})
    assert client.post(url + "/registry-check", json=stale, headers=admin).status_code == 409
    updated = client.get(url + "/route", headers=viewer).json()["profile"]
    assert updated["puc_valid_until"] is None and updated["puc_certificate_number"] is None
    assert updated["sources"]["puc_valid_until"]["source"] == "SITE"
    assert updated["owner_or_department"] is None and "owner_or_department" not in updated["sources"]
    audits = client.get("/api/v1/audit", headers=admin).json()
    own_checks = [row for row in audits if row["action"] == "vehicle_registry_check_recorded"
                  and row["details"]["registration"] == plate]
    assert {row["details"]["source"] for row in own_checks} == {"VAHAN_RC", "PARIVAHAN_PUC"}
    assert len(own_checks) == 2


def test_parking_and_visit_search(api):
    client, headers, camera, _ = api
    admin, viewer = headers["admin"], headers["viewer"]
    yard = dict(camera, id=camera["id"] + "_yard", name="Yard camera", direction="TRACKING",
                area="North car park")
    camera_api = f"/api/v1/cameras/{yard['id']}"
    assert client.put(camera_api, json=yard, headers=admin).status_code == 200
    legacy_camera = {key: value for key, value in yard.items() if key != "area"}
    assert client.put(camera_api, json=legacy_camera, headers=admin).json()["area"] == yard["area"]
    plate, second_plate = ["DEMO" + token_hex(5).upper() for _ in range(2)]
    url = f"/api/v1/vehicles/{plate}"
    second_url = f"/api/v1/vehicles/{second_plate}"
    start = datetime.now(timezone.utc) - timedelta(days=2, hours=3)
    entry = event(camera, plate, timestamp=start.isoformat())
    second_entry = event(camera, second_plate, timestamp=start.isoformat())
    sighting = event(yard, plate, "SIGHTING", timestamp=(start + timedelta(minutes=5)).isoformat())
    for payload in (entry, second_entry, sighting):
        response = client.post("/api/v1/events", json=payload, headers=admin)
        assert response.status_code == 201, response.text
    route = client.get(url + "/route", headers=viewer).json()
    assert route["visit_status"] == "INSIDE"
    assert route["duration_seconds"] >= 2 * 86400 + 3 * 3600
    assert route["history"][0]["camera_area"] == yard["area"]
    assert route["parking"] is None

    bay = {"entry_event_id": entry["event_uuid"], "zone": "North car park", "bay": "B17"}
    assert client.put(url + "/parking", json=bay, headers=viewer).status_code == 403
    confirmed = client.put(url + "/parking", json=bay, headers=admin)
    assert confirmed.status_code == 204, confirmed.text
    parking = client.get(url + "/route", headers=viewer).json()["parking"]
    assert parking["current"] and parking["bay"] == "B17"
    other = dict(bay, entry_event_id=second_entry["event_uuid"], zone="north  car park", bay="b17")
    assert client.put(second_url + "/parking", json=other, headers=admin).status_code == 409
    during_review = event(yard, plate, "SIGHTING", timestamp=datetime.now(timezone.utc).isoformat(),
                          status="PENDING")
    assert client.post("/api/v1/events", json=during_review, headers=admin).status_code == 201
    assert client.get(url + "/route", headers=viewer).json()["parking"]["current"]
    verified = client.post("/api/v1/events/manual-verify", headers=admin, json={
        "event_uuid": during_review["event_uuid"], "plate_number": plate,
    })
    assert verified.status_code == 200, verified.text
    assert not client.get(url + "/route", headers=viewer).json()["parking"]["current"]
    assert client.put(second_url + "/parking", json=other, headers=admin).status_code == 204
    assert client.put(second_url + "/parking", json=dict(other, zone=None, bay=None),
                      headers=admin).status_code == 204

    departure = start + timedelta(days=2, hours=1)
    exit_event = event(camera, plate, "OUT", timestamp=departure.isoformat())
    assert client.post("/api/v1/events", json=exit_event, headers=admin).status_code == 201
    route = client.get(url + "/route", headers=viewer).json()
    assert route["visit_status"] == "EXITED" and route["duration_seconds"] == 2 * 86400 + 3600
    assert datetime.fromisoformat(route["entry_time"]) == start
    assert datetime.fromisoformat(route["exit_time"]) == departure
    assert not route["parking"]["current"]
    assert client.put(url + "/parking", json=bay, headers=admin).status_code == 409
    reentry = event(camera, plate, timestamp=datetime.now(timezone.utc).isoformat())
    assert client.post("/api/v1/events", json=reentry, headers=admin).status_code == 201
    assert client.get(url + "/route", headers=viewer).json()["parking"] is None
    assert client.put(url + "/parking", json=bay, headers=admin).status_code == 409
    visits = client.get(url + "/visits", headers=viewer).json()
    assert [visit["status"] for visit in visits] == ["INSIDE", "EXITED"]
    assert client.get(url + "/visits?limit=1&offset=1", headers=viewer).json() == visits[1:]


def test_simultaneous_events_retries_and_conflicts(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    plate = "KA" + token_hex(6).upper()
    first, second = event(camera, plate), event(camera, plate, seconds=2)

    def send(row):
        result = client.post("/api/v1/events", json=row, headers=auth)
        return result.status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(send, [first, first, second, second])) == [200, 200, 201, 201]
    assert send({**first, "direction": "OUT"}) == 409
    inside = client.get("/api/v1/vehicles/inside", headers=auth).json()
    assert len([row for row in inside if row["registration_number"] == plate]) == 1


def test_verification_evidence_and_audit(api):
    client, headers, camera, evidence = api
    auth = headers["admin"]
    plate = "TS" + token_hex(6).upper()
    candidate = event(camera, "AP21AB1234", status="PENDING")
    image = candidate["event_uuid"] + ".jpg"
    (evidence / image).write_bytes(b"test fixture")
    candidate["snapshot_path"] = image
    candidate["observations"] = [{
        "frame_number": 1, "bbox": {"x1": 0, "y1": 0, "x2": 30, "y2": 10},
        "raw_text": "AP21 AB1234", "normalized_text": "AP21AB1234",
        "plate_confidence": 0.8, "ocr_confidence": 0.5, "quality": 3,
        "association": "MATCHED", "valid_format": True,
    }]
    created = client.post("/api/v1/events", json=candidate, headers=auth)
    assert created.status_code == 201, created.text
    assert created.json()["registration_number"] is None
    endpoint = f"/api/v1/events/{candidate['event_uuid']}/evidence/vehicle"
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=headers["viewer"]).content == b"test fixture"
    correction = {"event_uuid": candidate["event_uuid"], "plate_number": plate, "notes": "Manual check"}
    assert client.post("/api/v1/events/manual-verify", json=correction, headers=headers["viewer"]).status_code == 403
    result = client.post("/api/v1/events/manual-verify", json=correction, headers=auth)
    assert result.status_code == 200, result.text
    assert result.json()["registration_number"] == plate
    assert result.json()["plate_number"] == "AP21AB1234"
    assert result.json()["observations"][0]["raw_text"] == "AP21 AB1234"
    audit = client.get("/api/v1/audit", headers=auth).json()
    assert any(row["action"] == "plate_verified" and row["details"]["registration"] == plate for row in audit)


def test_toggle_replay_and_late_event(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    plate = "MH" + token_hex(6).upper()
    exit_event = event(camera, plate, "OUT", seconds=120)
    assert client.post("/api/v1/events", json=exit_event, headers=auth).status_code == 201
    assert client.post("/api/v1/events", json=event(camera, plate), headers=auth).status_code == 201
    alerts = client.get("/api/v1/alerts", headers=auth).json()
    assert not any(row["registration_number"] == plate for row in alerts)
    next_entry = event(camera, plate, seconds=240)
    for item in ("direction", "verification_status"):
        del next_entry[item]
    first = client.post("/api/v1/events/toggle", json=next_entry, headers=auth)
    retry = client.post("/api/v1/events/toggle", json=next_entry, headers=auth)
    assert (first.status_code, retry.status_code) == (201, 200)
    assert first.json() == retry.json()
    assert first.json()["direction"] == "IN"


def test_summary_and_history_filters(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    payload = event(camera, "DL" + token_hex(6).upper())
    assert client.post("/api/v1/events", json=payload, headers=auth).status_code == 201
    history = client.get("/api/v1/vehicles/history", params={
        "gate": camera["gate_id"], "direction": "IN", "verification": "AUTO",
    }, headers=auth)
    assert history.status_code == 200 and history.json()[0]["event_uuid"] == payload["event_uuid"]
    result = client.get("/api/v1/dashboard/summary", params={"day": "2026-03-12"}, headers=auth)
    assert result.status_code == 200, result.text
    assert result.json()["entries"] >= 1
    assert len(result.json()["hourly"]) == 24 and len(result.json()["daily"]) == 7
    for day in ("0001-01-01", "9999-12-31"):
        assert client.get("/api/v1/dashboard/summary", params={"day": day}, headers=auth).status_code == 422


def test_retention_keeps_the_event_ledger(api, monkeypatch):
    from backend import retention
    from backend.database import make_sessions
    from backend.models import Snapshot
    from sqlalchemy import select

    client, headers, camera, evidence = api
    item = event(camera, "TN" + token_hex(6).upper())
    name = item["event_uuid"] + ".jpg"
    image = evidence / name
    image.write_bytes(b"test evidence")
    result = client.post("/api/v1/events", json={**item, "snapshot_path": name},
                         headers=headers["admin"])
    assert result.status_code == 201, result.text
    with make_sessions().begin() as db:
        snapshot = db.scalar(select(Snapshot).where(Snapshot.path == name))
        snapshot.created_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr("sys.argv", ["retention", "--days", "30", "--apply"])
    retention.main()
    assert not image.exists()
    result = client.get(f"/api/v1/events/{item['event_uuid']}", headers=headers["viewer"])
    assert result.status_code == 200
    assert result.json()["event_uuid"] == item["event_uuid"] and result.json()["evidence"] == []


def alerts_for(client, auth, plate, **params):
    rows = client.get("/api/v1/alerts", params={"limit": 200, **params}, headers=auth).json()
    return [row for row in rows if row["registration_number"] == plate]


def test_watchlist_hits_possible_matches_and_corrections(api):
    client, headers, camera, _ = api
    auth, viewer = headers["admin"], headers["viewer"]
    unique = token_hex(5).upper().replace("B", "A").replace("D", "A")
    listed, lookalike = f"KA{unique}O", f"KA{unique}0"
    url = f"/api/v1/watchlist/{listed}"
    entry = {"level": "BLOCK", "reason": "Reported stolen"}
    assert client.put(url, json=entry, headers=viewer).status_code == 403
    assert client.get("/api/v1/watchlist", headers=viewer).status_code == 403
    assert client.put(url, json={**entry, "expires_at": "2020-01-01T00:00:00Z"}, headers=auth).status_code == 422
    assert client.put(url, json=entry, headers=auth).status_code == 204

    confirmed = event(camera, listed)
    assert client.post("/api/v1/events", json=confirmed, headers=auth).status_code == 201
    assert client.post("/api/v1/events", json=confirmed, headers=auth).status_code == 200
    hits = alerts_for(client, auth, listed, status="open")
    assert [(row["kind"], row["severity"], row["detail"], row["gate_id"]) for row in hits] == [
        ("WATCHLIST_HIT", "CRITICAL", "Reported stolen", camera["gate_id"]),
    ]
    assert alerts_for(client, viewer, listed)[0]["detail"] is None
    saved = next(row for row in client.get("/api/v1/watchlist?limit=200", headers=auth).json()
                 if row["registration_number"] == listed)
    assert saved["active"] and saved["inside"]

    pending = event(camera, lookalike, "OUT", seconds=60, status="PENDING")
    assert client.post("/api/v1/events", json=pending, headers=auth).status_code == 201
    possible = next(row for row in alerts_for(client, auth, listed) if row["event_uuid"] == pending["event_uuid"])
    assert (possible["kind"], possible["severity"]) == ("WATCHLIST_POSSIBLE", "WARNING")
    ack = f"/api/v1/alerts/{possible['id']}/acknowledge"
    assert client.post(ack, json={"notes": "Checking"}, headers=auth).status_code == 200

    def verify(plate):
        result = client.post("/api/v1/events/manual-verify", headers=auth,
                             json={"event_uuid": pending["event_uuid"], "plate_number": plate})
        assert result.status_code == 200, result.text
        return [row for row in alerts_for(client, auth, listed) if row["event_uuid"] == pending["event_uuid"]]

    promoted = verify(listed)
    assert [row["kind"] for row in promoted] == ["WATCHLIST_HIT"] and promoted[0]["acknowledged_at"] is None
    assert verify(lookalike) == []

    assert client.delete(url, headers=auth).status_code == 204
    assert client.delete(url, headers=auth).status_code == 404
    assert len(alerts_for(client, auth, listed)) == 1
    assert client.post("/api/v1/events", json=event(camera, listed, "OUT", seconds=90), headers=auth).status_code == 201
    assert len(alerts_for(client, auth, listed)) == 1


def test_expired_watchlist_entry_covers_only_events_before_expiry(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    plate = "GJ" + token_hex(6).upper()
    expiry = datetime.now(timezone.utc) + timedelta(hours=1)
    assert client.put(f"/api/v1/watchlist/{plate}", headers=auth, json={
        "level": "WATCH", "reason": "Visitor follow-up", "expires_at": expiry.isoformat()}).status_code == 204
    for offset in (-60, 60):
        body = {**event(camera, plate), "timestamp": (expiry + timedelta(seconds=offset)).isoformat()}
        assert client.post("/api/v1/events", json=body, headers=auth).status_code == 201
    hits = [row for row in alerts_for(client, auth, plate) if row["kind"].startswith("WATCHLIST")]
    assert len(hits) == 1 and hits[0]["severity"] == "WARNING"


def test_acknowledgement_survives_history_rebuild(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    plate = "RJ" + token_hex(6).upper()
    exit_event = event(camera, plate, "OUT", seconds=100)
    assert client.post("/api/v1/events", json=exit_event, headers=auth).status_code == 201
    alert = alerts_for(client, auth, plate)[0]
    url = f"/api/v1/alerts/{alert['id']}/acknowledge"
    assert client.post(url, json={"notes": "Checked"}, headers=headers["viewer"]).status_code == 403
    assert client.post(url, json={"notes": "  "}, headers=auth).status_code == 422
    assert client.post(url, json={"notes": "Entered before go-live"}, headers=auth).status_code == 200
    assert client.post(url, json={"notes": "Again"}, headers=auth).status_code == 409
    assert client.post("/api/v1/events", json=event(camera, plate, seconds=200), headers=auth).status_code == 201
    kept = alerts_for(client, auth, plate, status="acknowledged")
    assert [row["acknowledgement_notes"] for row in kept] == ["Entered before go-live"]
    # A late entry resolves the exception, so the alert is withdrawn.
    assert client.post("/api/v1/events", json=event(camera, plate, seconds=10), headers=auth).status_code == 201
    assert alerts_for(client, auth, plate) == []
    assert client.post(url, json={"notes": "Late"}, headers=auth).status_code == 404


def test_repeated_failed_sign_ins_are_throttled_and_audited(api):
    client, headers, _, _ = api
    username = next(row["actor"] for row in client.get("/api/v1/audit", headers=headers["admin"]).json()
                    if row["action"] == "sign_in" and row["actor"].startswith("viewer_"))
    bad = {"username": username, "password": "wrong"}
    codes = [client.post("/api/v1/auth/login", json=bad).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    assert int(client.post("/api/v1/auth/login", json=bad).headers["Retry-After"]) > 0
    assert client.post("/api/v1/auth/login", json={**bad, "username": "someone_else"}).status_code == 401
    failures = [row for row in client.get("/api/v1/audit", headers=headers["admin"]).json()
                if row["action"] == "sign_in_failed" and row["actor"] == username]
    assert len(failures) == 5


def test_movement_export_applies_filters_and_escapes_formulas(api):
    import csv

    client, headers, camera, _ = api
    auth = headers["admin"]
    first = event(camera, "HR" + token_hex(6).upper(), reason="=HYPERLINK(1)")
    second = event(camera, "HR" + token_hex(6).upper(), "OUT", seconds=5)
    for body in (first, second):
        assert client.post("/api/v1/events", json=body, headers=auth).status_code == 201
    url = "/api/v1/events/export.csv"
    params = {"gate": camera["gate_id"], "direction": "IN"}
    assert client.get(url, params=params, headers=headers["viewer"]).status_code == 403
    result = client.get(url, params=params, headers=auth)
    assert result.status_code == 200 and "attachment" in result.headers["content-disposition"]
    rows = list(csv.DictReader(result.text.splitlines()))
    assert [row["event_uuid"] for row in rows] == [first["event_uuid"]]
    assert rows[0]["reason"] == "'=HYPERLINK(1)" and rows[0]["timestamp"] == "2026-03-12T05:30:00+05:30"


def test_security_policy_and_summary_totals(api):
    client, headers, camera, _ = api
    auth = headers["admin"]
    before = client.get("/api/v1/dashboard/summary", headers=auth).json()
    assert client.post("/api/v1/events", json=event(camera, "PB" + token_hex(6).upper()), headers=auth).status_code == 201
    response = client.get("/api/v1/dashboard/summary", headers=auth)
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.json()["overstays"] == before["overstays"] + 1


@pytest.mark.parametrize("misread,correct", [("AA", "ZZ"), ("ZZ", "AA")])
def test_correction_moves_visit_in_either_plate_order(api, misread, correct):
    client, headers, camera, _ = api
    auth = headers["admin"]
    suffix = token_hex(6).upper()
    entry = event(camera, misread + suffix)
    assert client.post("/api/v1/events", json=entry, headers=auth).status_code == 201
    result = client.post("/api/v1/events/manual-verify", headers=auth,
                         json={"event_uuid": entry["event_uuid"], "plate_number": correct + suffix})
    assert result.status_code == 200, result.text
    visits = lambda plate: client.get(f"/api/v1/vehicles/{plate + suffix}/visits", headers=auth).json()
    assert visits(misread) == [] and len(visits(correct)) == 1
