import json
from pathlib import Path

import numpy as np
import pytest

from vision.live_preview import LivePreview
from vision.sources.base_source import Frame


@pytest.mark.parametrize("always_locked", [False, True])
def test_preview_handles_windows_reader_lock(tmp_path, monkeypatch, always_locked):
    preview = LivePreview(tmp_path, "camera-1")
    image = np.zeros((12, 16, 3), dtype=np.uint8)
    preview.publish(Frame(image, 0, 0.0, None), tracks=0, crossings=0)
    original_replace = Path.replace
    collisions = 0

    def replace_with_reader(self, target):
        nonlocal collisions
        if target == preview.metadata_path and (always_locked or collisions == 0):
            collisions += 1
            error = PermissionError("destination file is open")
            error.winerror = 5
            raise error
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", replace_with_reader)
    published = preview.publish(Frame(image, 1, 0.5, None), tracks=1, crossings=0)

    assert collisions >= 1
    assert published is not always_locked
    assert json.loads(preview.metadata_path.read_text())["number"] == (0 if always_locked else 1)
    assert not preview.ready()
    assert set(tmp_path.iterdir()) == {preview.image_path, preview.metadata_path}
