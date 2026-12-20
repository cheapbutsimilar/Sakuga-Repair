"""Shared filesystem operations for the CLI, studio and stdio tools."""

from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image

from . import media
from .exposures import groups
from .local import ENGINES, Upscaler
from .masks import click, mask_path, save_mask
from .repair import Segmenter
from .storage import checked, load_mask


def scan_summary(report):
    return {
        "aggressive": report.get("aggressive", False),
        "frames": report["video"]["count"],
        "rate": report["video"]["rate"],
        "exposures": len(report["proposals"]),
        "barriers": report["barriers"],
        "candidates": report["candidates"],
        "mixed_motion_review": report["mixed_motion_review"],
    }


def draft_summary(plan):
    return {
        "patches": list(map(int, plan["patches"])),
        "rejected": plan["rejected"],
        "accepted_exposures": [e["frames"][0] for e in plan["events"]],
    }


def set_mask(folder, first, *, image=None, point=None, models=None, replace=False):
    source, info, report = checked(folder)
    run = next((p for p in report["proposals"] if p["first"] == first), None)
    if run is None:
        raise ValueError("Choose the first frame of a complete exposure.")
    groups(report, first, run["last"])
    if not replace and mask_path(folder, first).exists():
        raise ValueError("Mask exists. Use --replace to update.")
    if (image is None) == (point is None):
        raise ValueError("Choose a grayscale mask PNG or a single point.")
    if image:
        matte = load_mask(image, (info["height"], info["width"]))
        method = "manual"
    else:
        frame = media.grab(source, info, [first])[first]
        matte = click(frame, *point, Segmenter(models) if models else None)
        method = "sam2" if models else "connected_color"
    if not matte.any() or matte.min() == 255:
        raise ValueError("A character mask must leave protected pixels.")
    path = save_mask(folder, first, matte)
    return {
        "first": first,
        "last": run["last"],
        "mask": path.name,
        "method": method,
        "coverage": round(float((matte > 0).mean()), 4),
    }


def upscale(source: Path, output: Path, engine="auto", scale=2):
    if output.exists():
        raise FileExistsError("Output exists. Choose a new path.")
    up = Upscaler(engine, scale)
    if output.suffix.lower() == ".png":
        with Image.open(source) as im:
            rgb = np.asarray(im.convert("RGB"))
        result = up(rgb)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as stream:
            Image.fromarray(result).save(stream, format="PNG")
    else:
        info = media.index_video(source)
        media.splice(source, info, {}, output, transform=up, scale=scale)
    return {
        "output": output.name,
        "engine": up.engine,
        "scale": scale,
        "fallback": up.engine == "lanczos" and engine in ("auto", *ENGINES),
    }


def configure():
    cv.setNumThreads(4)
