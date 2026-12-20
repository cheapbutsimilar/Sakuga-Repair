"""Conservative, transparent scan hints. Only explicit jobs can alter a frame."""

import cv2 as cv
import numpy as np

ROUTES = ("keep_original", "neighbor_copy", "smear_preserve", "ai_repaint")
LABELS = {
    "keep": "keep_original",
    "donor": "neighbor_copy",
    "redraw": "ai_repaint",
    "occlusion": "keep_original",
    "unsure": "keep_original",
}
FAST_FLOW = 3.0


def same_shot(report, n, m):
    return not any(min(n, m) < cut <= max(n, m) for cut in report["barriers"])


def route(*, damaged, fast_motion, normal_before, normal_after, donor):
    if fast_motion and normal_before and normal_after:
        return "smear_preserve"
    if not damaged:
        return "keep_original"
    return "neighbor_copy" if donor is not None else "ai_repaint"


def structure_score(left, middle, right):
    """Find local contour excursions supported by two agreeing adjacent drawings."""

    def register(flank):
        shift, confidence = cv.phaseCorrelate(flank, middle)
        if confidence < 0.25 or max(map(abs, shift)) > 0.2 * max(middle.shape):
            return flank
        transform = np.float32([[1, 0, shift[0]], [0, 1, shift[1]]])
        return cv.warpAffine(flank, transform, middle.shape[::-1], borderMode=cv.BORDER_REPLICATE)

    left, right = register(left), register(right)
    # Only count contour departures where the flanking poses locally agree.
    residual = np.minimum(cv.absdiff(left, middle), cv.absdiff(middle, right))
    excursion = residual - cv.absdiff(left, right)
    blocks = cv.resize(excursion, (24, 14), interpolation=cv.INTER_AREA)
    strongest = np.partition(blocks.ravel(), -3)[-3:]
    return float(max(0, strongest.mean()))


def contour(gray):
    edges = cv.Canny(gray, 55, 130)
    return cv.GaussianBlur(cv.dilate(edges, np.ones((3, 3), np.uint8)), (5, 5), 0).astype(
        np.float32
    )


def proposals(report, runs, *, aggressive=False, thumbnail=None):
    """Rank blur and optional contour outliers, retaining two-sided smear protection."""
    rows = report["rows"]
    sharp = [float(np.median([rows[n - 1].get("sharpness", 0) for n in run])) for run in runs]
    scores = []
    windows = []
    for i, run in enumerate(runs):
        neighbors = [
            j
            for j in range(max(0, i - 4), min(len(runs), i + 5))
            if j != i and same_shot(report, run[0], runs[j][0])
        ]
        windows.append(neighbors)
        baseline = float(np.median([sharp[j] for j in neighbors])) if neighbors else 0
        ratio = sharp[i] / baseline if baseline >= 2 else 1.0
        scores.append(float(np.clip(1 - ratio, 0, 1)))

    structure = [0.0] * len(runs)
    returns_to_pose = set()
    if aggressive and thumbnail is not None:
        # Compare whole drawings and also catch one-frame background glitches
        # inside a hold. Both sliding windows reset at shot boundaries.
        cuts = set(report["barriers"])
        drawings, frames = [], []
        for j, drawing in enumerate(runs):
            if drawing[0] in cuts:
                drawings.clear()
                frames.clear()
            for n in drawing:
                edge = contour(thumbnail(n))
                if n == drawing[0]:
                    drawings.append(edge)
                    if len(drawings) == 3:
                        structure[j - 1] = max(structure[j - 1], structure_score(*drawings))
                        if np.mean(cv.absdiff(drawings[0], drawings[2])) < 2:
                            returns_to_pose.add(j - 1)
                        drawings.pop(0)
                frames.append((j, edge))
                if len(frames) == 3:
                    i = frames[1][0]
                    if len(runs[i]) > 1:
                        structure[i] = max(structure[i], structure_score(*(im for _, im in frames)))
                    frames.pop(0)
        # A moving shot has a higher baseline than a held drawing. Discount
        # recurring activity before ranking isolated deviations.
        raw = structure.copy()
        for i, neighbors in enumerate(windows):
            nearby = [raw[j] for j in neighbors if j - 1 in windows[j] and j + 1 in windows[j]]
            baseline = np.median(nearby) if nearby else 0
            structure[i] = float(np.clip((raw[i] - baseline) / 140, 0, 1))
    threshold = 0.16 if aggressive else 0.22
    combined = [max(a, b) for a, b in zip(scores, structure, strict=True)]
    result = []
    for i, run in enumerate(runs):
        first, last = run[0], run[-1]
        left, right = i - 1, i + 1
        normal = [j for j in windows[i] if combined[j] < min(0.17, threshold) and sharp[j] >= 2]
        incoming = rows[first - 1]
        outgoing = rows[last] if last < len(rows) else {}
        speed = min(incoming.get("flow", 0), outgoing.get("flow", 0))
        # Strong entry AND exit with legible adjacent drawings protects intentional smears.
        # An isolated sharp discontinuity returning to the same drawing can
        # generate high optical flow even though there is no traversing pose.
        jump = i in returns_to_pose and structure[i] >= threshold and scores[i] < threshold
        fast = speed >= FAST_FLOW and not jump
        donor = min(
            (
                runs[j][0]
                for j in normal
                if abs(runs[j][0] - first) <= 12 and rows[runs[j][0] - 1].get("matches", 0) >= 8
            ),
            key=lambda n: abs(n - first),
            default=None,
        )
        damaged = combined[i] >= threshold
        selected = route(
            damaged=damaged,
            fast_motion=fast,
            normal_before=left in normal,
            normal_after=right in normal,
            donor=donor,
        )
        hint = {
            "keep_original": "No strong outlier",
            "neighbor_copy": "Soft contour, inspect a nearby key pose",
            "smear_preserve": "Fast motion between two clear key poses",
            "ai_repaint": "Soft contour, review for sheet repair",
        }[selected]
        if structure[i] >= threshold and selected in ("neighbor_copy", "ai_repaint"):
            hint = "Contour excursion between neighboring drawings. Inspect shape and alignment."
        result.append(
            {
                "first": first,
                "last": last,
                "route": selected,
                "reason": hint,
                "score": round(combined[i], 4),
                "softness": round(scores[i], 4),
                "structure": round(structure[i], 4),
                "flow": round(speed, 3),
                "donor_hint": donor if selected == "neighbor_copy" else None,
                "candidate": selected in ("ai_repaint", "neighbor_copy"),
            }
        )
    return result
