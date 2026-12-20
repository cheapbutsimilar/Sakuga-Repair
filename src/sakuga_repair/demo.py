"""An original, reproducible control clip. Never reads the user's footage or downloads assets."""

from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2 as cv
import numpy as np
from PIL import Image

from . import media
from .engine import draft
from .exposures import inspect
from .masks import save_mask
from .repair import apply_alpha
from .sheets import pack
from .storage import load_rgb, save, staging
from .verify import export

ART = Path(__file__).with_name("sample")
WIDTH, HEIGHT = 960, 540
COUNT = 42
FIRST, LAST = 7, 14


def drawing(n):
    return ((n - 1) // 2 if n <= 24 else (n - 25) // 3) % 6


class Harbor:
    def __init__(self):
        with Image.open(ART / "harbor.webp") as im:
            self.panorama = np.array(
                im.convert("RGB").resize((HEIGHT * 3, HEIGHT), Image.Resampling.LANCZOS)
            )
        self.cels = []
        with Image.open(ART / "courier.webp") as atlas:
            w, h = atlas.width // 3, atlas.height // 2
            for i in range(6):
                y, x = divmod(i, 3)
                image = atlas.crop((x * w, y * h, (x + 1) * w, (y + 1) * h)).convert("RGBA")
                color = np.array(image)
                # Discard only the near-transparent fringe from alpha quantization.
                color[..., 3] = np.where(
                    color[..., 3] < 48, 0, np.where(color[..., 3] > 180, 255, color[..., 3])
                )
                self.cels.append(color)

    def layers(self, n):
        index = drawing(n)
        off = round((n - 1) * (self.panorama.shape[1] - WIDTH) / (COUNT - 1))
        bg = self.panorama[:, off : off + WIDTH].copy()
        cv.ellipse(bg, (456, 490), (144, 7), 0, 0, 360, (30, 45, 57), -1, cv.LINE_AA)
        cel = self.cels[index]
        h, w = cel.shape[:2]
        x = [200, 202, 182, 199, 202, 196][index]
        area = np.s_[:h, x : x + w]
        mask = np.zeros((HEIGHT, WIDTH), np.uint8)
        mask[area] = cel[..., 3]
        layer = np.zeros_like(bg)
        layer[area] = cel[..., :3]
        return bg, layer, mask

    def frame(self, n, *, damaged):
        bg, layer, mask = self.layers(n)
        if damaged and FIRST <= n <= LAST:
            # Known error: smear the subject's ink only. The clean drawing stays out of scan.
            blurred = cv.GaussianBlur(layer, (0, 0), 9)
            layer[mask > 0] = blurred[mask > 0]
        return apply_alpha(bg, layer, mask)


def create_demo(folder: Path):
    with staging(folder) as root, TemporaryDirectory(dir=root.parent) as temp:
        scene = Harbor()
        source = Path(temp) / "Harbor Run.mov"
        info = {
            "width": WIDTH,
            "height": HEIGHT,
            "pts": list(range(COUNT)),
            "tail": 1,
            "time_base": str(Fraction(1, 24)),
            "rate": "24/1",
        }
        media.encode_rgb(source, info, (scene.frame(n, damaged=True) for n in range(1, COUNT + 1)))
        analysis = Path(temp) / "analysis"
        report = inspect(analysis, source)
        source.rename(root / source.name)
        (analysis / "thumbs").rename(root / "thumbs")
        report.update(source=source.name, sample=True)
        save(report, root / "scan.json")
        recipe = pack(root, FIRST, LAST)
        for page in recipe["sheets"]:
            board = load_rgb(root / "redraw" / page["input"]).copy()
            for index, run in enumerate(page["exposures"]):
                n = run[0]
                y, x = divmod(index, 2)
                area = np.s_[y * HEIGHT : (y + 1) * HEIGHT, x * WIDTH : (x + 1) * WIDTH]
                _, cel, alpha = scene.layers(n)
                # Simulate an artist return with clean ink. A binary interior keeps the
                # reference background out of the held edges of adjacent frames.
                mask = (alpha == 255).astype(np.uint8) * 255
                board[area][mask > 0] = cel[mask > 0]
                save_mask(root, n, mask)
            Image.fromarray(board).save(root / "redraw" / page["file"], compress_level=1)
        plan = draft(root, root / "redraw/jobs.json")
        if plan["rejected"]:
            raise ValueError(f"Unexpected control rejection: {plan['rejected']}")
        result = export(root, root / "master.mov")
    return result
