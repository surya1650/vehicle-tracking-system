"""Prepare the pinned Supervisely highway sample for local portal playback."""

import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from validation.fetch_assets import fetch

SOURCE = "https://github.com/supervisely-ecosystem/static-camera-vehicle-tracking-sample"
ARCHIVE_URL = f"{SOURCE}/releases/download/v1.0.0/project.zip"
SHA256 = "f51025b5659d9f43c97d435aba66cbee1efaa34547f925cce5054a3123d11fee"
FPS = 25  # The pinned MP4's video track has 512 ticks per frame on a 12800 Hz clock.


def prepare(root: Path) -> dict:
    archive = root / "project-v1.0.0.zip"
    fetch(archive, ARCHIVE_URL, SHA256)
    output = root / "playback"
    output.mkdir(exist_ok=True)

    with ZipFile(archive) as project, TemporaryDirectory(dir=output) as directory:
        staging = Path(directory)
        annotations = json.loads(project.read("project/ds0/ann/cars.mp4.json"))
        ids = json.loads(project.read("project/key_id_map.json"))
        objects = {item["key"]: ids["objects"][item["key"]] for item in annotations["objects"]}
        frames = [[] for _ in range(annotations["framesCount"])]
        for frame in annotations["frames"]:
            for figure in frame["figures"]:
                if figure["geometryType"] != "rectangle":
                    continue
                first, second = figure["geometry"]["points"]["exterior"]
                frames[frame["index"]].append([objects[figure["objectKey"]], *first, *second])
        manifest = {
            "camera_id": "supervisely-highway",
            "source_video_id": ids["videos"][annotations["key"]],
            "width": annotations["size"]["width"],
            "height": annotations["size"]["height"],
            "fps": FPS,
            "frames": frames,
            "tracks": sorted({box[0] for frame in frames for box in frame}),
        }
        video = staging / "supervisely-highway.mp4"
        with project.open("project/ds0/video/cars.mp4") as source, video.open("wb") as target:
            shutil.copyfileobj(source, target)
        metadata = staging / "highway.json"
        metadata.write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
        video.replace(output / video.name)
        metadata.replace(output / metadata.name)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/supervisely"))
    args = parser.parse_args()
    try:
        manifest = prepare(args.data_dir)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Prepared {manifest['camera_id']} with {len(manifest['tracks'])} annotated tracks.")


if __name__ == "__main__":
    main()
