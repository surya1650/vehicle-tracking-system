"""Persist a physical movement before any plate-recognition work."""

import json
from collections import Counter
from itertools import islice
from pathlib import Path

from vision.tracks import TrackState
from vision.tripwire import Crossing


class CrossingOutbox:
    def __init__(self, directory: Path, camera_id: str, gate_id: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.camera_id = camera_id
        self.gate_id = gate_id

    def record(self, crossing: Crossing, track: TrackState) -> None:
        path = self.directory / f"{crossing.event_uuid}.json"
        if path.exists() or (self.directory / ".sent" / path.name).exists():
            return
        if crossing.timestamp is None:
            raise ValueError("A gate crossing needs a source timestamp.")
        vehicles = [sample.vehicle for sample in islice(reversed(track.trajectory), 5)]
        category, count = Counter(vehicle.class_name for vehicle in vehicles).most_common(1)[0]
        confidence = round(max(vehicle.confidence for vehicle in vehicles if vehicle.class_name == category), 6)
        reliable = count * 2 > len(vehicles) and confidence >= 0.5
        payload = {
            "event_uuid": str(crossing.event_uuid), "timestamp": crossing.timestamp.isoformat(),
            "camera_id": self.camera_id, "gate_id": self.gate_id, "direction": crossing.direction,
            "track_id": crossing.track_id, "frame_number": crossing.frame_number,
            "vehicle_type": category if reliable else None, "class_confidence": confidence if reliable else None,
        }
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        temporary.replace(path)
