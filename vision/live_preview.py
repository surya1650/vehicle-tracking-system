"""Publish a bounded-rate, annotated JPEG and simple frame telemetry."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import cv2

from vision.sources.base_source import Frame

logger = logging.getLogger(__name__)


def _replace_preview(path: Path, data: bytes) -> bool:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_bytes(data)
        for delay in (0.01, 0.02, 0.04, 0.08, 0):
            try:
                temporary.replace(path)
                return True
            except PermissionError as error:
                # Windows readers can briefly block an atomic replacement.
                if getattr(error, "winerror", None) not in {5, 32, 33}:
                    raise
                if delay:
                    sleep(delay)
        logger.debug("live_preview_file_busy file=%s", path.name)
        return False
    finally:
        temporary.unlink(missing_ok=True)


class LivePreview:
    def __init__(self, directory: Path, camera: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.image_path = directory / f"{camera}.jpg"
        self.metadata_path = directory / f"{camera}.json"
        self.next_preview = 0.0

    def ready(self) -> bool:
        return monotonic() >= self.next_preview

    def publish(self, frame: Frame, tracks: int, crossings: int) -> bool:
        image = frame.image
        height, width = image.shape[:2]
        scale = min(1, 960 / max(height, width))
        if scale < 1:
            image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))),
                               interpolation=cv2.INTER_AREA)
        ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            raise RuntimeError("Could not encode the camera preview.")
        metadata = {
            "number": frame.number, "timestamp": frame.timestamp.isoformat() if frame.timestamp else None,
            "elapsed_seconds": frame.elapsed_seconds, "published_at": datetime.now(timezone.utc).isoformat(),
            "tracks": tracks, "crossings": crossings,
        }
        published = _replace_preview(self.image_path, jpeg.tobytes()) and _replace_preview(
            self.metadata_path, json.dumps(metadata).encode("utf-8"),
        )
        self.next_preview = monotonic() + 0.25
        return published
