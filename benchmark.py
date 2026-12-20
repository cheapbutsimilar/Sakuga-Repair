"""Controlled blur test on Harbor Run, with an optional legacy geometry benchmark."""

import argparse
from pathlib import Path

import cv2 as cv
import numpy as np

from sakuga_repair import media
from sakuga_repair.demo import Harbor
from sakuga_repair.local import inbetween
from sakuga_repair.repair import apply_alpha, choose_donor, recover_detail
from sakuga_repair.storage import save

BOXES = {
    421: (610, 274, 212, 256),
    423: (312, 300, 244, 232),
    425: (110, 314, 240, 228),
    427: (32, 78, 328, 296),
    429: (143, 8, 340, 270),
    431: (340, 90, 330, 263),
}


def benchmark(path, report):
    cv.setNumThreads(4)
    if path is None:
        scene = Harbor()
        frames = {n: scene.frame(n, damaged=False) for n in range(1, 25)}
        refs = {n: frames[n] for n in range(13, 25, 2)}
        boxes = {n: (430, 46, 108, 112) for n in range(1, 13, 2)}
    else:
        info = media.index_video(path)
        frames = media.grab(path, info, list(range(421, 463)))
        refs = {i: frames[i] for i in range(433, 463, 2)}
        boxes = BOXES
    rows = []
    for n, box in boxes.items():
        x, y, w, h = box
        target = frames[n]
        # Both exposures of every test pose are excluded. Each has the same defect.
        # The clean repeat is not labelled during search.
        damage = target.copy()
        area = np.s_[y + h // 4 : y + 3 * h // 4, x + w // 4 : x + 3 * w // 4]
        damage[area] = cv.GaussianBlur(target, (0, 0), 9)[area]

        def err(im, area=area, target=target):
            return round(float(cv.absdiff(im[area], target[area]).mean()), 3)

        try:
            patch, alpha, meta = choose_donor(damage, refs, box)
            region = alpha.copy()
            region[:] = 0
            region[area] = 255
            attempt = apply_alpha(damage, patch, region)
            detail, mask = recover_detail(damage, patch, region, 9)
            selective = apply_alpha(damage, detail, mask)
            donor = meta["donor"]
        except ValueError:
            attempt = damage
            selective = damage
            donor = None
        flow = None
        if n > min(boxes):
            # Independent oracle anchors for optical flow. The first pose has no left anchor.
            flow = err(inbetween(frames[n - 1], frames[n + 2], 1 / 3))
        rows.append(
            {
                "frame": n,
                "box": box,
                "donor": donor,
                "damaged": err(damage),
                "repair_or_keep": err(attempt),
                "detail_only": err(selective),
                "flow": flow,
            }
        )
    data = {
        "metric": "MAE in central damaged rectangle, 8-bit RGB. Lower is better.",
        "rows": rows,
        "common_means": {
            k: round(float(np.mean([r[k] for r in rows if r["flow"] is not None])), 3)
            for k in ("damaged", "repair_or_keep", "detail_only", "flow")
        },
    }
    save(data, report)
    print(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, nargs="?", help="Optional legacy test clip with the original geometry"
    )
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    benchmark(args.source, args.report)
