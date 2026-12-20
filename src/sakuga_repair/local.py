"""Offline edge cleanup, optical flow diagnostics and optional NCNN scaling."""

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2 as cv
import numpy as np
from PIL import Image

from .repair import gray
from .storage import load_rgb

ENGINES = {"realesrgan": "realesrgan-ncnn-vulkan", "waifu2x": "waifu2x-ncnn-vulkan"}


def flow(a, b):
    return cv.calcOpticalFlowFarneback(a, b, None, 0.5, 4, 19, 3, 5, 1.2, 0)


def motion(a, b):
    """Magnitude of fast local motion after subtracting the median camera vector."""
    field = flow(a, b).reshape(-1, 2)
    pan = np.median(field, axis=0)
    residual = np.linalg.norm(field - pan, axis=1)
    # Express motion at a common 192-pixel long edge, regardless of source resolution.
    factor = 192 / max(a.shape)
    return {
        "flow": float(np.percentile(residual, 96) * factor),
        "pan": float(np.linalg.norm(pan) * factor),
    }


def inbetween(a, b, fraction):
    """Optical-flow baseline for the controlled benchmark. Never used on masters."""
    if a.shape != b.shape or not 0 <= fraction <= 1:
        raise ValueError("Check interpolation endpoints")
    h, w = a.shape[:2]
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    ga, gb = gray(a), gray(b)

    def warp(im, displacement, weight):
        dx, dy = cv.split(displacement * weight)
        return cv.remap(im, x - dx, y - dy, cv.INTER_LINEAR, borderMode=cv.BORDER_REFLECT101)

    return cv.addWeighted(
        warp(a, flow(ga, gb), fraction),
        1 - fraction,
        warp(b, flow(gb, ga), 1 - fraction),
        fraction,
        0,
    )


def polish(rgb):
    """Bounded luminance-only unsharp on soft contours. Flat fills stay identical."""
    lum = gray(rgb).astype(np.float32)
    soft = cv.GaussianBlur(lum, (0, 0), 1.25)
    strength = cv.magnitude(cv.Sobel(lum, cv.CV_32F, 1, 0), cv.Sobel(lum, cv.CV_32F, 0, 1))
    gate = np.clip((strength - 10) / 45, 0, 1) * np.clip((450 - strength) / 180, 0, 1)
    # Do not invent dark/bright halos outside the local palette.
    low, high = cv.erode(lum, None), cv.dilate(lum, None)
    offset = np.rint(np.clip((lum - soft) * gate * 0.9, -10, 10))
    offset = np.clip(lum + offset, low, high) - lum
    return np.clip(rgb.astype(np.float32) + offset[:, :, None], 0, 255).astype(np.uint8)


class Upscaler:
    """Explicitly local. A missing executable falls back, a broken one is reported."""

    def __init__(self, engine="auto", scale=2):
        if engine not in ("auto", "lanczos", *ENGINES) or scale not in (2, 4):
            raise ValueError("Choose auto, realesrgan, waifu2x or lanczos and a 2x/4x scale")
        self.scale = scale
        self.engine, self.executable = "lanczos", None
        for key, program in ENGINES.items():
            if engine in ("auto", key) and (path := shutil.which(program)):
                self.engine, self.executable = key, str(Path(path).resolve())
                break

    def __call__(self, rgb):
        h, w = rgb.shape[:2]
        if self.engine == "lanczos":
            image = cv.resize(
                rgb, (w * self.scale, h * self.scale), interpolation=cv.INTER_LANCZOS4
            )
            return cv.addWeighted(image, 1.3, cv.GaussianBlur(image, (0, 0), 1), -0.3, 0)
        with TemporaryDirectory() as tmp:
            source, dest = Path(tmp) / "in.png", Path(tmp) / "out.png"
            Image.fromarray(rgb).save(source)
            cmd = [self.executable, "-i", str(source), "-o", str(dest), "-s", str(self.scale)]
            if self.engine == "realesrgan":
                cmd.extend(["-n", "realesr-animevideov3"])
            else:
                cmd.extend(["-n", "0"])
            try:
                result = subprocess.run(
                    cmd,
                    cwd=Path(self.executable).parent,
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    timeout=300,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise ValueError(f"{self.engine} timed out.") from exc
            if result.returncode or not dest.is_file():
                raise ValueError(
                    f"{self.engine} failed. " + result.stderr.decode(errors="replace")[-400:]
                )
            out = load_rgb(dest)
            if out.shape != (h * self.scale, w * self.scale, 3):
                raise ValueError("Upscaler returned unexpected dimensions.")
            return out
