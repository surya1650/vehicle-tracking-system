"""Read synthetic journey plates from vehicle crops with the project OCR worker."""

import argparse
import csv
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2

from vision.recognition import normalize


def score_event(event: dict, root: Path, labels: list[dict], capture, worker, scratch: Path) -> dict:
    expected = event["registration"]
    sample_frame = int(event["frame"])
    offsets = (0, 5, 10) if event["event"] == "PARKED" else (-12, -6, 0)
    readings = []
    for offset in offsets:
        position = sample_frame + offset
        item = next(vehicle for vehicle in labels[position]["vehicles"] if vehicle["vehicle_id"] == event["vehicle_id"])
        x1, y1, x2, y2 = item["bbox_xyxy"]
        capture.set(cv2.CAP_PROP_POS_FRAMES, position)
        ok, frame = capture.read()
        if not ok:
            raise RuntimeError(f"Could not read {event['camera_id']} frame {position}.")
        candidate = scratch / "vehicle.png"
        cv2.imwrite(str(candidate), frame[y1:y2, x1:x2])
        worker.stdin.write(json.dumps(str(candidate)) + "\n")
        worker.stdin.flush()
        line = worker.stdout.readline()
        if not line:
            raise RuntimeError("The OCR subprocess stopped before returning its results.")
        result = json.loads(line)
        detections = result.get("plates", [])
        readings.append({"frame": position, "plates": detections, "error": result.get("error")})
        if offset == offsets[0]:
            a, b, c, d = item["plate_bbox_xyxy"]
            sample = root / "plate-crops" / f"{event['camera_id']}-{event['vehicle_id']}.png"
            cv2.imwrite(str(sample), frame[b:d, a:c])
    exact = sum(any(normalize(item["raw_text"]) == expected for item in reading["plates"]) for reading in readings)
    return {"camera_id": event["camera_id"], "vehicle_id": event["vehicle_id"], "event": event["event"],
            "expected_registration": expected, "exact_frames": exact, "samples": readings}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--ocr-python", required=True, type=Path)
    parser.add_argument("--cache", type=Path, default=Path(".cache/ocr"))
    args = parser.parse_args()
    root = args.directory
    with (root / "expected-events.csv").open(encoding="utf-8", newline="") as source:
        expected = list(csv.DictReader(source))
    (root / "plate-crops").mkdir(exist_ok=True)
    results = []
    with TemporaryDirectory() as directory, subprocess.Popen([
        str(args.ocr_python.absolute()), "-u", "-m", "vision.anpr_worker", "--cache", str(args.cache),
    ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8") as worker:
        try:
            for camera in dict.fromkeys(event["camera_id"] for event in expected):
                folder = root / camera
                rows = [json.loads(line) for line in (folder / "labels.jsonl").read_text(encoding="utf-8").splitlines()]
                capture = cv2.VideoCapture(str(folder / "input.mp4"))
                try:
                    for event in expected:
                        if event["camera_id"] == camera:
                            results.append(score_event(event, root, rows, capture, worker, Path(directory)))
                finally:
                    capture.release()
        finally:
            worker.stdin.close()
    report = {
        "method": "Three samples from each event. The project plate detector and OCR operate on ground-truth vehicle crops.",
        "events_tested": len(results), "events_with_exact_read": sum(row["exact_frames"] > 0 for row in results),
        "events_with_two_exact_frames": sum(row["exact_frames"] >= 2 for row in results),
        "frames_tested": sum(len(row["samples"]) for row in results),
        "exact_frames": sum(row["exact_frames"] for row in results), "results": results,
    }
    (root / "ocr-accuracy.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{report['events_with_exact_read']}/{report['events_tested']} events had an exact read.")


if __name__ == "__main__":
    main()
