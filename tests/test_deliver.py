import json

import httpx
import pytest

from vision.deliver import DeliveryClient


@pytest.fixture
def client():
    delivery = DeliveryClient("http://example.test", "worker", "password")
    try:
        yield delivery
    finally:
        delivery.close()


def test_limited_delivery_keeps_rejected_files_and_reaches_later_events(client, tmp_path, monkeypatch):
    older = tmp_path / "01.json"
    newer = tmp_path / "02.json"
    for path in (older, newer):
        path.write_text(json.dumps({"event_uuid": path.stem, "timestamp": "2026-01-01T00:00:00Z"}),
                        encoding="utf-8")

    attempts = []

    def submit(_method, _path, *, json):
        event_id = json["event_uuid"]
        attempts.append(event_id)
        return httpx.Response(422 if event_id == older.stem else 201)

    monkeypatch.setattr(client, "request", submit)
    assert not client.send_dir(tmp_path, "camera", "gate", limit=1)
    assert client.send_dir(tmp_path, "camera", "gate", limit=1)
    assert not client.send_dir(tmp_path, "camera", "gate", limit=1)
    assert attempts == [older.stem, newer.stem, older.stem]
    assert older.is_file()
    assert (tmp_path / ".sent" / newer.name).is_file()


def test_delivery_skips_non_object_json(client, tmp_path, monkeypatch):
    malformed = tmp_path / "01.json"
    malformed.write_text("[]", encoding="utf-8")
    valid = tmp_path / "02.json"
    valid.write_text('{"timestamp": "2026-01-01T00:00:00Z"}', encoding="utf-8")
    monkeypatch.setattr(client, "request", lambda *_args, **_kwargs: httpx.Response(201))

    assert not client.send_dir(tmp_path, "camera", "gate")
    assert malformed.is_file()
    assert (tmp_path / ".sent" / valid.name).is_file()
