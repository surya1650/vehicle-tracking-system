"""Build staged gate and parking clips with the project's detector and tracker."""

import argparse
import json
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from validation.fetch_assets import ASSETS, TRAFFIC_ASSETS, fetch
from vision.sources.base_source import Frame
from vision.sources.file_source import FileVideoSource
from vision.tracking import draw_tracks
from vision.tracks import BoundingBox, Vehicle


@dataclass(frozen=True)
class Scene:
    id: str
    title: str
    minute: int
    asset: tuple[str, str, str]
    attribution: str
    interval: int
    truth: str | None = None
    size: tuple[int, int] | None = None
    seconds: int | None = None


SCENES = (
    Scene("entry-gate", "Entry gate", 0, ASSETS[0], "Ultralytics public ANPR demo", 3,
          "public-portrait-complete.json"),
    Scene("exit-gate", "Exit gate", 5, TRAFFIC_ASSETS[1], "Intel IoT Developer Kit | CC BY 4.0", 2,
          "intel-mixed-traffic.json"),
    Scene("parking-outdoor", "Outdoor parking", 10, (
        "videos/parking-drive.mp4", "https://videos.pexels.com/video-files/40242636/17189410_1080_1920_60fps.mp4",
        "e8847ff79023963411472320c15566f54bb713be953970111adc3a26d3099de7",
    ), "Hamza Awan | Pexels", 2, size=(720, 1280)),
    Scene("parking-garage", "Garage aisle", 15, (
        "videos/parking-garage.mp4", "https://videos.pexels.com/video-files/8996215/8996215-uhd_3840_2160_30fps.mp4",
        "b277f3e469c3e1e796d73ee8881ead858c6fa0461230b4970c957424d2ed676a",
    ), "Kindel Media | Pexels", 2, size=(1280, 720), seconds=7),
)

# Selected spaces in the fixed outdoor view, traced in the 214 x 380 reference frame.
BAYS = (
    ("A01", "occupied", ((82, 233), (176, 233), (116, 348), (10, 348))),
    ("A02", "vacant", ((179, 234), (213, 234), (213, 315), (196, 348), (120, 348))),
    ("A03", "vacant", ((73, 120), (109, 120), (151, 164), (112, 164))),
)


def ffmpeg(executable: str, source: Path, target: Path, filters: list[str] | None = None,
           seconds: int | None = None) -> None:
    command = [executable, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-an"]
    if filters:
        command += ["-vf", ",".join(filters)]
    if seconds:
        command += ["-t", str(seconds)]
    subprocess.run(command + ["-c:v", "libx264", "-crf", "21", "-preset", "fast", "-pix_fmt", "yuv420p",
                              "-movflags", "+faststart", str(target)], check=True)


def read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def expected_crossings(truth: dict) -> list[dict]:
    labels = {item["object_id"]: item["vehicle_type"] for item in truth["vehicles"]}
    return [{"frame_number": item["frame_number"], "direction": item["direction"],
             "vehicle_type": labels[item["object_id"]]} for item in truth["crossings"]]


def overlay(scene: Scene, frame: Frame, tracks: dict, totals: Counter, line: list | None) -> None:
    image = frame.image
    height, width = image.shape[:2]
    scale = max(0.46, width / 1450)
    padding = max(8, round(13 * scale))
    row = max(19, round(30 * scale))
    if line:
        cv2.line(image, tuple(line[:2]), tuple(line[2:]), (255, 185, 35), 3, cv2.LINE_AA)
    if scene.id == "parking-outdoor":
        for bay, status, coordinates in BAYS:
            polygon = np.array([(round(x * width / 214), round(y * height / 380))
                                for x, y in coordinates], dtype=np.int32)
            color = (65, 126, 255) if status == "occupied" else (137, 235, 84)
            cv2.polylines(image, [polygon], True, color, 3, cv2.LINE_AA)
            x, y = tuple(polygon[-1])
            cv2.putText(image, f"{bay} {status}", (x + 4, y - 7), cv2.FONT_HERSHEY_SIMPLEX,
                        scale, color, 2, cv2.LINE_AA)
    vehicles = [Vehicle(**{**item, "bbox": BoundingBox(**item["bbox"])}) for item in tracks.get("vehicles", [])]
    draw_tracks(image, vehicles)
    details = (f"IN {totals['IN']:02d}    OUT {totals['OUT']:02d}" if line else
               "3 reference bays | 1 occupied" if scene.id == "parking-outdoor" else "Moving camera | tracking stress test")
    stamp = frame.timestamp.isoformat(sep=" ", timespec="seconds")
    text = (f"{scene.title.upper()}  /  TEST REPLAY", f"{stamp}    {details}")
    size = max(cv2.getTextSize(item, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)[0][0] for item in text)
    cv2.rectangle(image, (0, 0), (min(width, size + padding * 2), row * 2 + padding), (22, 28, 36), cv2.FILLED)
    for index, item in enumerate(text, 1):
        cv2.putText(image, item, (padding, row * index), cv2.FONT_HERSHEY_SIMPLEX,
                    scale, (239, 249, 248) if index == 1 else (207, 223, 226), 1, cv2.LINE_AA)


def build_scene(scene: Scene, data: Path, output: Path, day: str, encoder: str) -> dict:
    folder = output / scene.id
    folder.mkdir()
    asset, url, checksum = scene.asset
    fetch(data / asset, url, checksum)
    clean = folder / "input.mp4"
    if scene.size:
        width, height = scene.size
        ffmpeg(encoder, data / asset, clean, [f"scale={width}:{height}", "fps=15"], scene.seconds)
    else:
        shutil.copyfile(data / asset, clean)
    truth_path = Path(__file__).parent / scene.truth if scene.truth else None
    truth = json.loads(truth_path.read_text(encoding="utf-8")) if truth_path else None
    line = truth["tripwire"] if truth else None
    start = f"{day}T09:{scene.minute:02d}:00+05:30"
    telemetry = folder / "tracks.jsonl"
    command = [sys.executable, "-m", "vision.run_video", str(clean), "--track", "--device", "cpu",
               "--weights", str(data / ASSETS[1][0]), "--start-time", start,
               "--inference-interval", str(scene.interval), "--tracks-jsonl", str(telemetry),
               "--report", str(folder / "diagnostics.json")]
    with TemporaryDirectory() as temporary:
        scratch = Path(temporary) / "crossings"
        if line:
            command += ["--tripwire", ",".join(map(str, line)), "--tripwire-mode", "AUTO", "--entry-side", "positive",
                        "--live-camera", scene.id, "--live-dir", str(Path(temporary) / "live"),
                        "--crossing-gate", "stage-gate", "--crossing-outbox", str(scratch)]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        events = sorted((json.loads(path.read_text(encoding="utf-8")) for path in scratch.glob("*.json")),
                        key=lambda item: item["frame_number"])
    tracks = {row["number"]: row for row in read_lines(telemetry)}
    expected = expected_crossings(truth) if truth else []
    (folder / "events.json").write_text(json.dumps({"expected": expected, "detected": events,
                                                  "parking_reference": "See manifest for marked outdoor bays" if scene.id == "parking-outdoor" else None},
                                                 indent=2) + "\n", encoding="utf-8")
    index = 0
    totals = Counter()
    current = {}
    intermediate = folder / ".overlay.mp4"
    with FileVideoSource(clean, datetime.fromisoformat(start)) as source:
        metadata = source.metadata
        writer = cv2.VideoWriter(str(intermediate), cv2.VideoWriter_fourcc(*"mp4v"), metadata.fps,
                                 (metadata.width, metadata.height))
        if not writer.isOpened():
            raise RuntimeError(f"Could not write {intermediate}")
        try:
            for frame in source:
                current = tracks.get(frame.number, current)
                while index < len(events) and events[index]["frame_number"] <= frame.number:
                    totals[events[index]["direction"]] += 1
                    index += 1
                overlay(scene, frame, current, totals, line)
                writer.write(frame.image)
        finally:
            writer.release()
    ffmpeg(encoder, intermediate, folder / "annotated.mp4")
    intermediate.unlink()
    return {"id": scene.id, "title": scene.title, "source_download": url, "source_sha256": checksum,
            "attribution": scene.attribution, "start_time": start, "width": metadata.width,
            "height": metadata.height, "fps": metadata.fps, "frames": metadata.frame_count,
            "tripwire": line, "interval": scene.interval,
            "expected": expected, "detected": events,
            "reference_bays": [{"id": bay, "state": status, "polygon_normalized": [[x / 214, y / 380] for x, y in points]}
                               for bay, status, points in BAYS] if scene.id == "parking-outdoor" else []}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--day", default="2026-11-18", type=date.fromisoformat)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose an unused output directory.")
    name, url, checksum = ASSETS[1]
    fetch(args.data_dir / name, url, checksum)
    args.output.mkdir(parents=True)
    scenes = [build_scene(scene, args.data_dir, args.output, args.day.isoformat(), args.ffmpeg) for scene in SCENES]
    (args.output / "manifest.json").write_text(json.dumps({
        "purpose": "Staged replays using unrelated public camera views. Times and gate roles are assigned for testing.",
        "parking": "Outdoor bay states are manual reference labels. Garage footage has a moving camera.",
        "scenes": scenes,
    }, indent=2) + "\n", encoding="utf-8")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
