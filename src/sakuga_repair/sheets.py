"""PNG-only handoff. Character sheets advance by drawing, background sheets by frame."""

from functools import lru_cache

import cv2 as cv
import numpy as np
from PIL import Image

from . import media
from .exposures import groups
from .repair import tile
from .storage import checked, child, inside, load_rgb, save, staging

MODES = ("character", "background", "both")


def layers(mode):
    if mode not in MODES:
        raise ValueError("Use character, background or both.")
    return MODES[:2] if mode == "both" else (mode,)


def pack(folder, first, last, name="redraw", mode="character"):
    source, info, report = checked(folder)
    runs = groups(report, first, last)
    recipe = {
        "version": 1,
        "source_sha256": report["sha256"],
        "mode": mode,
        "range": [first, last],
        "donors": [],
        "sheets": [],
    }
    h, w = info["height"], info["width"]
    with staging(child(folder, name)) as root:
        for layer in layers(mode):
            items = runs if layer == "character" else [[n] for g in runs for n in g]
            for index in range(0, len(items), 4):
                batch = items[index : index + 4]
                frames = media.grab(source, info, [g[0] for g in batch])
                board = np.zeros((2 * h, 2 * w, 3), np.uint8)
                for k, g in enumerate(batch):
                    y, x = divmod(k, 2)
                    board[y * h : (y + 1) * h, x * w : (x + 1) * w] = frames[g[0]]
                prefix = "bg-" if layer == "background" else ""
                stem = f"{prefix}page-{index // 4 + 1:02d}"
                Image.fromarray(board).save(root / f"{stem}-input.png")
                recipe["sheets"].append(
                    {
                        "layer": layer,
                        "input": f"{stem}-input.png",
                        "file": f"{stem}-return.png",
                        "first": batch[0][0],
                        "last": batch[-1][-1],
                        "exposures": batch,
                    }
                )
        save(recipe, root / "jobs.json")
    return recipe


def verify_tile(source, clean):
    def reduced(im):
        return cv.resize(cv.cvtColor(im, cv.COLOR_RGB2GRAY), (64, 36), interpolation=cv.INTER_AREA)

    a, b = reduced(source), reduced(clean)
    sim = float(cv.matchTemplate(a, b, cv.TM_CCOEFF_NORMED)[0, 0])
    if (
        a.std() < 4
        or b.std() < 4
        or not np.isfinite(sim)
        or sim < 0.64
        or cv.absdiff(a, b).mean() > 38
    ):
        raise ValueError("Layout check failed. Review the returned tile.")
    return round(sim, 4)


class Returns:
    """Validate complete maps before opening any returned sheet, including split background pages."""

    def __init__(self, base, recipe, report, mode):
        self.mapping = {}
        self.masks = {}
        self.runs = {}
        self._board = lru_cache(maxsize=2)(load_rgb)
        sheets = recipe.get("sheets", [])
        for job in sheets:
            a, b = job["first"], job["last"]
            layer = job.get("layer", "character")
            if layer not in layers(mode):
                raise ValueError("Unexpected layer. Pack again with the requested mode.")
            if layer == "character":
                items = groups(report, a, b)
            else:
                if (
                    type(a) is not int
                    or type(b) is not int
                    or not 1 <= a <= b <= len(report["rows"])
                ):
                    raise ValueError("Background range outside clip.")
                if b - a >= 4 or any(a < cut <= b for cut in report["barriers"]):
                    raise ValueError("Background sheet crosses a cut or has too many tiles.")
                items = [[n] for n in range(a, b + 1)]
            if len(items) > 4 or items != job.get("exposures", items):
                raise ValueError("Check sheet frame map against the scan.")
            path = inside(base, job["file"])
            if not path.exists() and len(sheets) == 1 and (base / "return.png").exists():
                path = inside(base, "return.png")
            for k, item in enumerate(items):
                key = (layer, item[0])
                if key in self.mapping:
                    raise ValueError("Duplicate sheet tile")
                self.mapping[key] = (path, k)
            for key, mask in job.get("masks", {}).items():
                self.add_mask(int(key), inside(base, mask))
        for key, mask in recipe.get("masks", {}).items():
            self.add_mask(int(key), inside(base, mask))
        if not sheets:
            return
        if "range" in recipe:
            # Background pages can end in the middle of a drawing, the combined set cannot.
            runs = groups(report, *recipe["range"])
        else:
            from .exposures import timeline

            covered = {n for _, n in self.mapping}
            runs = [g for g in timeline(report) if any(n in covered for n in g)]
        self.runs = {g[0]: g for g in runs}
        expected = {
            (layer, n)
            for g in runs
            for layer in layers(mode)
            for n in (g if layer == "background" else g[:1])
        }
        if expected != set(self.mapping):
            raise ValueError("Incomplete layer map. Include every frame of each full exposure.")
        for path, _ in set(self.mapping.values()):
            if not path.is_file():
                raise ValueError(f"Missing returned sheet {path.name}")

    def add_mask(self, first, path):
        if first in self.masks and self.masks[first] != path:
            raise ValueError("Conflicting character mattes")
        self.masks[first] = path

    def fetch(self, layer, n, original):
        path, index = self.mapping[layer, n]
        board = self._board(path)
        clean = tile(board, index, original.shape)
        score = verify_tile(original, clean)
        return clean, {
            "layer": layer,
            "frame": n,
            "tile": index + 1,
            "sheet": path.name,
            "similarity": score,
        }
