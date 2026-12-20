"""Store a foreground matte once. Inversion happens only at composition time."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import cv2 as cv
import numpy as np
from PIL import Image

from .repair import Segmenter, automatic_matte, held_support
from .storage import inside, load_mask


def mask_path(folder, first):
    return inside(folder, f"masks/{first}.png")


def save_mask(folder, first, mask):
    path = mask_path(folder, first)
    path.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        Image.fromarray(mask).save(pending, format="PNG")
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)
    return path


def click(image, x, y, model=None):
    if not (0 <= x < image.shape[1] and 0 <= y < image.shape[0]):
        raise ValueError("Select a point in the frame")
    if model is not None:
        return model.click(image, x, y)
    # A transparent, explicitly labelled, model-free connected color selection.
    mask = np.zeros((image.shape[0] + 2, image.shape[1] + 2), np.uint8)
    cv.floodFill(
        image.copy(),
        mask,
        (x, y),
        (0, 0, 0),
        (24,) * 3,
        (24,) * 3,
        4 | cv.FLOODFILL_FIXED_RANGE | cv.FLOODFILL_MASK_ONLY | (255 << 8),
    )
    return mask[1:-1, 1:-1].copy()


class Mattes:
    def __init__(self, folder, manual, models):
        self.folder = folder
        self.manual = manual
        self.models = models
        self.segmenter = None

    def get(self, run, originals, clean, *, allow_support=False):
        path = self.manual.get(run[0], mask_path(self.folder, run[0]))
        if path.exists() or run[0] in self.manual:
            mask = load_mask(path, clean.shape)
            if not mask.any() or mask.min() == 255:
                raise ValueError("A foreground mask must leave protected pixels.")
            return mask, {
                "manual_mask": path.name,
                "mask_source": "recipe" if run[0] in self.manual else "project",
            }
        if len(run) < 2:
            raise ValueError("Unique drawing requires an explicit character mask.")
        if allow_support and self.models is None:
            support = held_support([originals[n] for n in run])
            return support * 255, {"mask_source": "held_support"}
        if self.segmenter is None:
            self.segmenter = Segmenter(self.models)
        return automatic_matte([originals[n] for n in run], clean, self.segmenter)
