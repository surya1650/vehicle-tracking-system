"""Compare Gate Monitor detections with a synchronized simulation's ground truth."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from vision.evaluate import coords, iou


def read_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def score_capture(root: Path, camera: dict, fps: int, interval: int) -> dict:
    directory = root / camera["camera_id"]
    actual_tracks = directory / "detector-tracks.jsonl"
    parking = camera["mode"] == "parking"
    with TemporaryDirectory() as temporary:
        outbox = Path(temporary) / "crossings"
        command = [sys.executable, "-m", "vision.run_video", str(directory / "input.mp4"), "--track", "--device", "cpu",
                   "--start-time", camera["start_time"], "--inference-interval", str(interval),
                   "--tracks-jsonl", str(actual_tracks), "--report", str(directory / "detector-report.json")]
        if not parking:
            command += ["--tripwire", ",".join(map(str, camera["tripwire"])), "--tripwire-mode", "AUTO",
                        "--entry-side", camera["entry_side"], "--crossing-outbox", str(outbox),
                        "--crossing-gate", "journey-test", "--live-camera", camera["camera_id"],
                        "--live-dir", str(Path(temporary) / "live")]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        actual = [json.loads(path.read_text(encoding="utf-8")) for path in outbox.glob("*.json")]
    if parking:
        ground = {row["frame"]: row["vehicles"] for row in read_rows(directory / "labels.jsonl")}
        visible = matched = 0
        classes = Counter()
        for observed in read_rows(actual_tracks):
            for vehicle in ground[observed["number"]]:
                if vehicle["state"] != "parked":
                    continue
                visible += 1
                candidates = [(iou(vehicle["bbox_xyxy"], coords(item["bbox"])), item["class_name"])
                              for item in observed["vehicles"] if item["track_id"] is not None]
                score, category = max(candidates, default=(0, "unknown"))
                if score >= .5:
                    matched += 1
                    classes[category] += 1
        return {"camera_id": camera["camera_id"], "bay": camera["bay"], "parked_frames_tested": visible,
                "parked_frames_with_matching_track": matched, "detector_classes": dict(classes)}
    unmatched = sorted(actual, key=lambda item: item["frame_number"])
    matches, missed = [], []
    for identity, seconds in camera["schedule"]:
        nearby = [(abs(item["frame_number"] / fps - seconds), index) for index, item in enumerate(unmatched)
                  if item["direction"] == camera["mode"] and abs(item["frame_number"] / fps - seconds) <= 1.5]
        if not nearby:
            missed.append(f"SIM-{identity:03d}")
            continue
        _, index = min(nearby)
        matched = unmatched.pop(index)
        matches.append({"vehicle_id": f"SIM-{identity:03d}", "expected_frame": seconds * fps, **matched})
    return {"camera_id": camera["camera_id"], "expected": len(camera["schedule"]), "detected": len(actual),
            "matched": matches, "missed": missed, "unexpected": unmatched}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--interval", type=int, default=3)
    parser.add_argument("--camera", help="Score one camera and write its report beside its video")
    args = parser.parse_args()
    manifest = json.loads((args.directory / "manifest.json").read_text(encoding="utf-8"))
    cameras = [camera for camera in manifest["cameras"] if not args.camera or camera["camera_id"] == args.camera]
    if not cameras or args.interval < 1:
        parser.error("Choose an existing camera and a positive inference interval.")
    target = args.directory / args.camera if args.camera else args.directory
    results = [score_capture(args.directory, camera, manifest["fps"], args.interval) for camera in cameras]
    (target / "accuracy.json").write_text(json.dumps({"interval": args.interval, "results": results}, indent=2) + "\n",
                                          encoding="utf-8")


if __name__ == "__main__":
    main()
