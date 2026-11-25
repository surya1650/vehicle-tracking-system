"""Render a repeatable, timestamped gate and parking simulation from photo cutouts."""

import argparse
import csv
import json
import subprocess
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

from validation.fetch_assets import fetch


WIDTH, HEIGHT, FPS, LINE = 960, 540, 10, 290
SEG_URL = "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n-seg.pt"
SEG_SHA256 = "a7cd8f929e1903d78a12a48efecab430209f18dc46cb96c3599a5980c63c423c"
ENTRY_TIMES = (9, 26, 44, 63, 83, 102, 121, 140, 160, 181, 201, 221, 241, 263, 288)
EXIT_ORDER = (2, 4, 1, 7, 8, 3, 5, 10, 6, 9)
EXIT_TIMES = (12, 38, 64, 90, 116, 142, 171, 197, 230, 266)
LOTS = (("north-lot", "A02", 350), ("staff-lot", "B04", 463), ("covered-lot", "C01", 577),
        ("visitor-lot", "D03", 463), ("east-lot", "E05", 577))
PLATE_CENTERS = ((.54, .52), (.585, .71), (.575, .48), (.57, .54), (.58, .56),
                 (.54, .66), (.56, .52), (.56, .665), (.50, .68), (.57, .79),
                 (.455, .50), (.56, .57), (.59, .67), (.59, .69), (.46, .53))


def vehicle_id(number: int) -> str:
    return f"SIM-{number:03d}"


def registration(number: int) -> str:
    return f"XX12AB{1200 + number}"


def plate_assets(source: Path) -> tuple[dict, dict]:
    assets, boxes = {}, {}
    for number, (cx, cy) in enumerate(PLATE_CENTERS, 1):
        path = source / f"{vehicle_id(number)}.png"
        sprite = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if sprite is None or sprite.shape[2] != 4:
            raise ValueError(f"Expected a vehicle cutout at {path}.")
        sprite = cv2.resize(sprite, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        h, w = sprite.shape[:2]
        pw, ph = round(w * .55), round(w * .55 / 4.2)
        x, y = round(cx*w - pw/2), round(cy*h - ph/2)
        border = max(2, ph // 16)
        cv2.rectangle(sprite, (x, y), (x+pw, y+ph), (58, 61, 60, 255), -1)
        cv2.rectangle(sprite, (x+border, y+border), (x+pw-border, y+ph-border), (247, 248, 246, 255), -1)
        text = registration(number)
        font = cv2.FONT_HERSHEY_SIMPLEX
        scale = .87 * pw / cv2.getTextSize(text, font, 1, 1)[0][0]
        thickness = max(2, round(scale * 2))
        tw, th = cv2.getTextSize(text, font, scale, thickness)[0]
        cv2.putText(sprite, text, (x+(pw-tw)//2, y+(ph+th)//2), font, scale,
                    (16, 17, 18, 255), thickness, cv2.LINE_AA)
        assets[number] = sprite
        boxes[number] = (x/w, y/h, (x+pw)/w, (y+ph)/h)
    return assets, boxes


def extract_assets(data: Path, destination: Path) -> dict[int, np.ndarray]:
    sample = data / "supervisely" / "playback"
    truth = json.loads((sample / "highway.json").read_text(encoding="utf-8"))
    weights = data / "models" / "yolov8n-seg.pt"
    fetch(weights, SEG_URL, SEG_SHA256)
    model = YOLO(str(weights))
    cap = cv2.VideoCapture(str(sample / "supervisely-highway.mp4"))
    good = {}
    try:
        for frame_number, boxes in enumerate(truth["frames"]):
            ok, image = cap.read()
            if not ok:
                raise RuntimeError(f"Missing highway frame {frame_number}.")
            if frame_number % 8:
                continue
            candidates = [item for item in boxes if item[1] > 5 and item[2] > 4 and item[3] < image.shape[1] - 5
                          and item[4] < image.shape[0] - 5 and (item[3] - item[1]) * (item[4] - item[2]) > 1800]
            if not candidates:
                continue
            result = model.predict(image, device="cpu", classes=[2], imgsz=640, conf=.32,
                                   retina_masks=True, verbose=False)[0]
            if result.masks is None:
                continue
            for bounds, confidence, mask in zip(result.boxes.xyxy.cpu().numpy(), result.boxes.conf.cpu().numpy(),
                                                result.masks.data.cpu().numpy(), strict=True):
                left, top, right, bottom = bounds
                area = (right - left) * (bottom - top)
                overlaps = []
                for tag, x1, y1, x2, y2 in candidates:
                    shared = max(0, min(x2, right) - max(x1, left)) * max(0, min(y2, bottom) - max(y1, top))
                    overlaps.append((shared / (area + (x2 - x1) * (y2 - y1) - shared), tag))
                overlap, tag = max(overlaps)
                rear_view = (left + right) / 2 < 690
                score = float(confidence) * overlap * area ** .35 * (1.23 if rear_view else 1)
                if overlap < .55 or score <= good.get(tag, (0,))[0]:
                    continue
                x, y, w, h = cv2.boundingRect(mask.astype(np.uint8))
                if min(w, h) < 24 or mask.sum() / (w * h) < .42:
                    continue
                alpha = cv2.GaussianBlur(mask[y:y+h, x:x+w].astype(np.uint8) * 255, (3, 3), .6)
                good[tag] = (score, np.dstack((image[y:y+h, x:x+w], alpha)))
    finally:
        cap.release()
    choices = sorted(good, key=lambda tag: good[tag][0], reverse=True)[:15]
    if len(choices) != 15:
        raise RuntimeError(f"Found {len(choices)} suitable vehicle cutouts. Expected 15.")
    destination.mkdir()
    assets = {index: good[tag][1] for index, tag in enumerate(choices, 1)}
    for index, cutout in assets.items():
        cv2.imwrite(str(destination / f"{vehicle_id(index)}.png"), cutout)
    (destination / "source-tracks.json").write_text(json.dumps(dict(zip(map(vehicle_id, assets), choices)), indent=2),
                                                   encoding="utf-8")
    return assets


def pavement(source: Path) -> np.ndarray:
    camera = cv2.VideoCapture(str(source))
    camera.set(cv2.CAP_PROP_POS_FRAMES, 388)
    ok, frame = camera.read()
    camera.release()
    if not ok:
        raise RuntimeError("Could not read the pavement texture from the Intel replay.")
    return cv2.resize(frame[180:370, 220:560], (WIDTH, HEIGHT), interpolation=cv2.INTER_CUBIC)


def camera_view(texture: np.ndarray, variant: int, parking: bool) -> np.ndarray:
    tint = ((8, 1, -9), (1, 1, 6), (-3, 0, 3), (5, 3, -1), (-23, -23, -20), (2, -2, 4), (-1, 1, 0))[variant]
    view = np.clip(texture.astype(np.int16) + tint, 0, 255).astype(np.uint8)
    if parking:
        cv2.rectangle(view, (0, 0), (WIDTH, 142), (82, 88, 88), -1)
        for x in (294, 407, 521, 634):
            cv2.line(view, (x, 148), (x, 289), (188, 195, 200), 3, cv2.LINE_AA)
        cv2.line(view, (294, 149), (634, 149), (202, 207, 208), 4, cv2.LINE_AA)
        cv2.line(view, (92, 451), (868, 451), (174, 180, 185), 2, cv2.LINE_AA)
        for x in (70, 240, 690, 865):
            cv2.rectangle(view, (x, 96), (x+22, 157), (55, 63, 62), -1)
    else:
        left = np.int32([(0, 0), (367, 0), (223, HEIGHT), (0, HEIGHT)])
        right = np.int32([(594, 0), (WIDTH, 0), (WIDTH, HEIGHT), (740, HEIGHT)])
        edge = (73, 93, 81) if variant == 0 else (82, 81, 71)
        cv2.fillConvexPoly(view, left, edge)
        cv2.fillConvexPoly(view, right, edge)
        for points in (((367, 0), (223, HEIGHT)), ((594, 0), (740, HEIGHT))):
            cv2.line(view, *points, (188, 191, 188), 7, cv2.LINE_AA)
        booth_x = 203 if variant == 0 else 669
        cv2.rectangle(view, (booth_x, 156), (booth_x+104, 244), (73, 79, 76), -1)
        cv2.rectangle(view, (booth_x+5, 163), (booth_x+99, 210), (99, 119, 128), -1)
        for x in (335, 625):
            cv2.rectangle(view, (x, 254), (x+12, 287), (33, 173, 216), -1)
    return view


def paste_vehicle(image: np.ndarray, cutout: np.ndarray, x: float, bottom: float, height: int,
                  plate: tuple | None = None) -> tuple[tuple, tuple | None] | None:
    width = round(cutout.shape[1] * height / cutout.shape[0])
    sprite = cv2.resize(cutout, (width, height), interpolation=cv2.INTER_AREA if height < cutout.shape[0] else cv2.INTER_LINEAR)
    left, top = round(x - width / 2), round(bottom - height)
    img_h, img_w = image.shape[:2]
    x1, y1, x2, y2 = max(0, left), max(0, top), min(img_w, left + width), min(img_h, top + height)
    if x1 >= x2 or y1 >= y2:
        return None
    crop = sprite[y1-top:y2-top, x1-left:x2-left]
    alpha = crop[:, :, 3:4].astype(np.uint16)
    target = image[y1:y2, x1:x2]
    target[:] = ((crop[:, :, :3].astype(np.uint16) * alpha + target.astype(np.uint16) * (255-alpha)) // 255).astype(np.uint8)
    plate_box = None
    if plate:
        pl, pt, pr, pb = plate
        coords = (round(left+pl*width), round(top+pt*height), round(left+pr*width), round(top+pb*height))
        if 0 <= coords[0] < coords[2] <= img_w and 0 <= coords[1] < coords[3] <= img_h:
            plate_box = coords
    return (x1, y1, x2, y2), plate_box


def encoder(executable: str, target: Path, factor: int) -> subprocess.Popen:
    return subprocess.Popen([executable, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
                             "-pix_fmt", "bgr24", "-s", f"{WIDTH*factor}x{HEIGHT*factor}", "-r", str(FPS), "-i", "-",
                             "-an", "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "21",
                             "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(target)], stdin=subprocess.PIPE)


def stamp(day: date, elapsed: float) -> datetime:
    site_offset = timezone(timedelta(hours=5, minutes=30))
    return datetime.combine(day, time(9), site_offset) + timedelta(seconds=elapsed)


def render(scene: dict, base: np.ndarray, assets: dict, output: Path, day: date, ffmpeg: str,
           plates: dict) -> None:
    folder = output / scene["camera_id"]
    folder.mkdir()
    parking = scene["mode"] == "parking"
    factor = 2 if plates else 1
    base = cv2.resize(base, (WIDTH*factor, HEIGHT*factor), interpolation=cv2.INTER_CUBIC) if plates else base
    raw = encoder(ffmpeg, folder / "input.mp4", factor)
    marked = encoder(ffmpeg, folder / "annotated.mp4", factor)
    try:
        with (folder / "labels.jsonl").open("w", encoding="utf-8") as labels:
            for frame in range(scene["duration_seconds"] * FPS):
                elapsed = frame / FPS
                timestamp = stamp(day, scene["start_second"] + elapsed).isoformat(timespec="milliseconds")
                image = base.copy()
                boxes = []
                for number, when in scene["schedule"]:
                    if parking:
                        progress = min(1, elapsed / when)
                        x = 480 + (scene["bay_x"] - 480) * progress
                        bottom = 625 - 343 * progress
                        height = 93
                    else:
                        delta = elapsed - when
                        if abs(delta) > 6:
                            continue
                        bottom = LINE - 56 * delta
                        x = 480 + (bottom-LINE) * .06
                        height = int(np.clip(110 + (bottom-LINE) * .18, 57, 156))
                    visible = paste_vehicle(image, assets[number], x*factor, bottom*factor,
                                            height*factor, plates.get(number))
                    if visible:
                        bounds, plate_box = visible
                        boxes.append({"vehicle_id": vehicle_id(number), "bbox_xyxy": bounds,
                                      "state": "parked" if parking and elapsed >= when else "moving"})
                        if plates:
                            boxes[-1].update(registration=registration(number), plate_bbox_xyxy=plate_box)
                raw.stdin.write(image.tobytes())
                if parking:
                    left, right = scene["bay_x"] - 54, scene["bay_x"] + 54
                    cv2.rectangle(image, (left*factor, 149*factor), (right*factor, 288*factor), (67, 212, 147), 2*factor)
                    cv2.putText(image, scene["bay"], ((left+5)*factor, 169*factor), cv2.FONT_HERSHEY_SIMPLEX, .5*factor, (67, 212, 147), factor)
                    info = f"{scene['camera_id']} / {scene['bay']} / " + ("PARKED" if elapsed >= scene["schedule"][0][1] else "ARRIVING")
                else:
                    cv2.line(image, (300*factor, LINE*factor), (660*factor, LINE*factor), (247, 178, 48), 2*factor)
                    total = sum(elapsed >= when for _, when in scene["schedule"])
                    info = f"{scene['mode']} gate / {total:02d} of {len(scene['schedule']):02d} crossings"
                for item in boxes:
                    x1, y1, x2, y2 = item["bbox_xyxy"]
                    cv2.rectangle(image, (x1, y1), (x2, y2), (67, 212, 147), 2*factor)
                    text = item["vehicle_id"]
                    if plates:
                        text += "  " + item["registration"]
                        if item["plate_bbox_xyxy"]:
                            x3, y3, x4, y4 = item["plate_bbox_xyxy"]
                            cv2.rectangle(image, (x3, y3), (x4, y4), (247, 178, 48), 2)
                    cv2.putText(image, text, (x1, max(16*factor, y1 - 5*factor)), cv2.FONT_HERSHEY_SIMPLEX,
                                .55*factor, (67, 212, 147), 2*factor, cv2.LINE_AA)
                cv2.rectangle(image, (0, 0), (WIDTH*factor, 51*factor), (27, 34, 42), -1)
                cv2.putText(image, info.upper(), (13*factor, 21*factor), cv2.FONT_HERSHEY_SIMPLEX, .57*factor, (237, 246, 247), factor)
                cv2.putText(image, f"{timestamp}   SYNTHETIC TEST", (13*factor, 42*factor), cv2.FONT_HERSHEY_SIMPLEX,
                            .49*factor, (202, 219, 224), factor)
                marked.stdin.write(image.tobytes())
                labels.write(json.dumps({"frame": frame, "timestamp": timestamp, "vehicles": boxes}) + "\n")
    finally:
        for process in (raw, marked):
            process.stdin.close()
        codes = [process.wait() for process in (raw, marked)]
        if any(codes):
            raise RuntimeError(f"Video encoding failed for {scene['camera_id']}.")
    print(f"Rendered {scene['camera_id']}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--day", default="2026-11-24", type=date.fromisoformat)
    parser.add_argument("--plate-assets", type=Path, help="Use existing cutouts to render a Full HD OCR fixture")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    if args.plate_assets:
        assets, plates = plate_assets(args.plate_assets)
        with (args.output / "expected-plates.csv").open("w", encoding="utf-8", newline="") as target:
            writer = csv.writer(target)
            writer.writerow(("vehicle_id", "registration"))
            writer.writerows((vehicle_id(number), registration(number)) for number in sorted(assets))
    else:
        assets, plates = extract_assets(args.data_dir, args.output / "assets"), {}
    texture = pavement(args.data_dir / "videos" / "intel-person-bicycle-car-detection.mp4")
    scenes = [
        {"camera_id": "entry-gate", "mode": "IN", "start_second": 0, "duration_seconds": 300,
         "tripwire": [300, LINE, 660, LINE], "entry_side": "negative", "schedule": list(enumerate(ENTRY_TIMES, 1))},
        {"camera_id": "exit-gate", "mode": "OUT", "start_second": 1500, "duration_seconds": 300,
         "tripwire": [300, LINE, 660, LINE], "entry_side": "positive", "schedule": list(zip(EXIT_ORDER, EXIT_TIMES))},
    ]
    for index, (name, bay, x) in enumerate(LOTS):
        scenes.append({"camera_id": name, "mode": "parking", "start_second": 480 + 120 * index,
                       "duration_seconds": 20, "schedule": [(11 + index, 8)], "bay": bay, "bay_x": x})
    events = []
    for index, scene in enumerate(scenes):
        render(scene, camera_view(texture, index, scene["mode"] == "parking"), assets, args.output, args.day,
               args.ffmpeg, plates)
        if plates and "tripwire" in scene:
            scene["tripwire"] = [point * 2 for point in scene["tripwire"]]
        scene["start_time"] = stamp(args.day, scene["start_second"]).isoformat()
        for number, when in scene["schedule"]:
            events.append({"timestamp": stamp(args.day, scene["start_second"] + when).isoformat(),
                           "camera_id": scene["camera_id"], "event": "PARKED" if scene["mode"] == "parking" else scene["mode"],
                           "vehicle_id": vehicle_id(number), "frame": when * FPS, "vehicle_type": "car",
                           "bay": scene.get("bay", "")})
            if plates:
                events[-1]["registration"] = registration(number)
    events.sort(key=lambda event: event["timestamp"])
    with (args.output / "expected-events.csv").open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=list(events[0]))
        writer.writeheader()
        writer.writerows(events)
    vehicles = sorted({event["vehicle_id"] for event in events if event["event"] == "IN"})
    exited = sorted({event["vehicle_id"] for event in events if event["event"] == "OUT"})
    parked = [event for event in events if event["event"] == "PARKED"]
    assert set(vehicles) - set(exited) == {event["vehicle_id"] for event in parked}
    factor = 2 if plates else 1
    (args.output / "manifest.json").write_text(json.dumps({
        "purpose": "Synthetic CCTV sequence using photo cutouts. Camera-local detector tracks need spatial and temporal matching to simulation IDs.",
        "timezone": "Asia/Kolkata", "report_date": args.day.isoformat(), "fps": FPS,
        "size": [WIDTH*factor, HEIGHT*factor], "plate_format": r"XX12AB[0-9]{4}" if plates else None,
        "entries": len(vehicles), "exits": len(exited), "parked_at_end": parked, "cameras": scenes,
        "sources": {"vehicle_cutouts": "https://ecosystem.supervisely.com/projects/static-camera-vehicle-tracking-sample",
                    "road_texture": "https://github.com/intel-iot-devkit/sample-videos/tree/57978890822836f2b4743852f04f62fc511757e4"},
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
