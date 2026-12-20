"""Small original, deterministic RGB fixtures. No network, models or external footage."""

import shutil
from pathlib import Path

import cv2 as cv
import numpy as np
import pytest
from PIL import Image

from sakuga_repair import media
from sakuga_repair.actions import configure
from sakuga_repair.exposures import inspect
from sakuga_repair.masks import save_mask
from sakuga_repair.storage import load_rgb

W, H = 192, 108
CEL = np.s_[18:90, 50:142]


def sequence(n=18):
    rng = np.random.default_rng(12345)
    bg = rng.integers(20, 210, (H, W, 3), dtype=np.uint8)
    cels = [rng.integers(20, 220, (72, 92, 3), dtype=np.uint8) for _ in range(3)]
    for index in range(n):
        frame = np.roll(bg, index * 3, axis=1)
        drawing = cels[(index // 2) % 3].copy()
        drawing[5:18, 7:31] = [246, 132, 37]
        if index in (6, 7):
            drawing[25:43, 32:52] = cv.GaussianBlur(drawing, (7, 7), 2)[25:43, 32:52]
        frame[CEL] = drawing
        yield frame


def video(path, n=18, *, variable=False):
    pts = [0]
    for j in range(1, n):
        pts.append(pts[-1] + (2 if variable and j % 3 == 0 else 1))
    media.encode_rgb(
        path, dict(width=W, height=H, pts=pts, time_base="1/24", rate="24/1", tail=1), sequence(n)
    )
    return path


@pytest.fixture(scope="session")
def sample(tmp_path_factory):
    configure()
    base = tmp_path_factory.mktemp("source")
    source = video(base / "shot.mov")
    project = base / "job"
    report = inspect(project, source)
    assert any(p["first"] == 7 and p["last"] == 8 for p in report["proposals"])
    return base


@pytest.fixture
def job(sample, tmp_path):
    path = tmp_path / "job"
    shutil.copytree(sample / "job", path)
    shutil.copyfile(sample / "shot.mov", tmp_path / "shot.mov")
    return path


@pytest.fixture
def masked(job):
    mask = np.zeros((H, W), np.uint8)
    mask[CEL] = 255
    for n in (5, 7, 9, 11, 13):
        save_mask(job, n, mask)
    return job


def artist(root: Path, recipe):
    """An external editor changes different channels in the two passes."""
    for page in recipe["sheets"]:
        grid = load_rgb(root / page["input"]).copy()
        channel = int(page["layer"] == "background")
        grid[:, :, channel] = np.minimum(grid[:, :, channel], 240) + 10
        Image.fromarray(grid).save(root / page["file"])
