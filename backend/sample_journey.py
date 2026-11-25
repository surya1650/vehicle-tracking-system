"""Read the local synthetic OCR fixture for the portal's sample player."""

import csv
import json
from pathlib import Path
from typing import Literal

from fastapi import HTTPException

JourneyCamera = Literal["entry-gate", "exit-gate", "north-lot", "staff-lot", "covered-lot", "visitor-lot", "east-lot"]


def journey_file(root: Path, *parts: str) -> Path:
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "The requested OCR sample file is unavailable.")
    return path


def journey_details(root: Path) -> dict:
    def load(name: str) -> dict:
        return json.loads(journey_file(root, name).read_text(encoding="utf-8"))

    try:
        manifest = load("manifest.json")
        with journey_file(root, "expected-events.csv").open(encoding="utf-8", newline="") as source:
            events = [{**row, "frame": int(row["frame"])} for row in csv.DictReader(source)]
        ocr = load("ocr-accuracy.json") if (root / "ocr-accuracy.json").exists() else None
        worker = load("ocr-worker-smoke.json") if (root / "ocr-worker-smoke.json").exists() else None
        cameras = [{key: camera[key] for key in ("camera_id", "start_time", "duration_seconds")}
                   for camera in manifest["cameras"]]
        return {
            "date": manifest["report_date"], "timezone": manifest["timezone"], "fps": manifest["fps"],
            "entries": manifest["entries"], "exits": manifest["exits"], "parked": len(manifest["parked_at_end"]),
            "cameras": cameras, "events": events, "ocr": ocr, "worker": worker,
        }
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "The OCR sample data could not be read.") from None
