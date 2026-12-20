"""Low-resolution diagnostics. Each row describes the transition INTO a 1-based frame."""

from fractions import Fraction

import cv2 as cv
import numpy as np
from PIL import Image

from . import media
from .local import motion
from .routing import proposals
from .storage import digest, relative_source, save, staging


def features(im, orb):
    gray = cv.cvtColor(im, cv.COLOR_RGB2GRAY)
    points, desc = orb.detectAndCompute(gray, None)
    hist = cv.calcHist([im], [0, 1, 2], None, [8] * 3, [0, 256] * 3)
    return gray, np.array([p.pt for p in points], np.float32), desc, hist / hist.sum()


def geometry(a, b):
    """Track dominant texture. On a tracking shot that can be the person OR the set."""
    if a[2] is None or b[2] is None or len(b[2]) < 2:
        return 0, 0.0, 0.0
    pairs = cv.BFMatcher(cv.NORM_HAMMING).knnMatch(a[2], b[2], k=2)
    matches = [p for p, q in pairs if p.distance < 0.76 * q.distance]
    if len(matches) < 5:
        return 0, 0.0, 0.0
    x = np.array([a[1][p.queryIdx] for p in matches])
    y = np.array([b[1][p.trainIdx] for p in matches])
    m, keep = cv.estimateAffinePartial2D(x, y, ransacReprojThreshold=2.5, maxIters=500)
    if m is None:
        return 0, 0.0, 0.0
    ok = keep.ravel().astype(bool)
    return (
        int(ok.sum()),
        float(np.median(np.linalg.norm(x[ok] - y[ok], axis=1))),
        float(np.linalg.norm(m[0, :2])),
    )


def transition(a, b):
    n, shift, scale = geometry(a, b)
    d = cv.absdiff(a[0], b[0])
    blocks = cv.resize(d.astype("float32"), (48, 27), interpolation=cv.INTER_AREA)
    stable = blocks < 4
    area = cv.connectedComponentsWithStats(stable.astype("uint8"))[2][1:, 4]
    return {
        "mad": float(d.mean()),
        "hist": cv.compareHist(a[3], b[3], cv.HISTCMP_BHATTACHARYYA),
        "still": float(stable.mean()),
        "island": float(area.max(initial=0) / blocks.size),
        "busy": float((blocks > 18).mean()),
        "matches": n,
        "shift": shift,
        "scale": scale,
    }


def scan(source, info, thumbnails):
    ratio = Fraction(info["time_base"])
    orb = cv.ORB_create(nfeatures=550, fastThreshold=11, edgeThreshold=10)
    size = tuple(
        max(32, round(480 * info[k] / max(info["width"], info["height"])))
        for k in ("width", "height")
    )
    rows = []
    prev = prev_small = None
    for i, fr in enumerate(media.decoded(source, info), 1):
        reduced = media.rgb(fr, info, size)
        feat = features(reduced, orb)
        scale = min(1, 192 / max(feat[0].shape))
        small = cv.resize(feat[0], None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
        sharpness = float(cv.Laplacian(feat[0], cv.CV_32F).var())
        row = (
            transition(prev, feat)
            if prev
            else dict.fromkeys(
                ("mad", "hist", "still", "island", "busy", "matches", "shift", "scale"),
                0,
            )
        )
        row.update(motion(prev_small, small) if prev else {"flow": 0, "pan": 0})
        row["sharpness"] = sharpness
        prev_small = small
        thumb = cv.resize(reduced, tuple(max(1, x // 2) for x in size), interpolation=cv.INTER_AREA)
        Image.fromarray(thumb).save(thumbnails / f"{i}.jpg", quality=86)
        rows.append(
            dict(
                frame=i,
                seconds=round(float(fr.pts * ratio), 6),
                **{k: round(v, 5) for k, v in row.items()},
            )
        )
        prev = feat
    return rows


def analyze(rows):
    """Find periodic low-change intervals even when another layer moves on every frame.

    Require three consecutive exposures with the same period and phase. Never group
    across even an ambiguous cut. Unknown transitions retain their native timing.
    """
    barriers = set()
    for r in rows:
        if r["mad"] > 25 and (r["hist"] > 0.30 or (r["matches"] < 5 and r["busy"] > 0.85)):
            barriers.add(r["frame"])
    activity = np.array([0.55 * r["busy"] + 0.006 * r["mad"] - 0.75 * r["still"] for r in rows])
    peaks = {
        i + 1
        for i in range(1, len(rows) - 1)
        if min(activity[i] - activity[i - 1], activity[i] - activity[i + 1]) > 0.065
    }
    # Results are proposals. A group covers [start, start+period) in frame space.
    intervals = {}
    for p in (2, 3):
        for start in sorted(peaks):
            if not all(start + j * p in peaks for j in (1, 2)):
                continue
            if start + 3 * p - 1 > len(rows) or any(
                i in barriers for i in range(start + 1, start + 3 * p)
            ):
                continue
            if any(i in peaks and (i - start) % p for i in range(start, start + 3 * p)):
                continue
            for a in range(start, start + 3 * p, p):
                still = rows[a : a + p - 1]
                if min(x["still"] for x in still) < 0.035:
                    continue
                if min(activity[a - 1] - activity[i] for i in range(a, a + p - 1)) > 0.055:
                    intervals[a] = p
    runs = []
    for a, p in sorted(intervals.items()):
        if runs and a <= runs[-1]["last"]:
            continue
        if runs and runs[-1]["last"] == a - 1 and p == runs[-1]["period"] and a not in barriers:
            runs[-1]["last"] = a + p - 1
        else:
            runs.append({"first": a, "last": a + p - 1, "period": p})
    # At frame 1 there is no incoming transition to qualify as a peak. Extend
    # the first train back by one exposure only when its hold matches the train.
    if runs:
        head = runs[0]
        p = head["period"]
        if (
            head["first"] == p + 1
            and head["last"] >= 4 * p
            and not any(1 < cut <= p + 1 for cut in barriers)
            and min(rows[i]["still"] for i in range(1, p)) >= 0.035
            and all(activity[p] - activity[i] > 0.055 for i in range(1, p))
            and abs(float(np.mean(activity[1:p]) - np.mean(activity[p + 1 : 2 * p]))) < 0.08
        ):
            head["first"] = 1
    candidates = []
    for group in runs:
        a, b, p = group["first"], group["last"], group["period"]
        starts = list(range(a, b + 1, p))
        if len(starts) < 3:
            continue
        holds = [r for r in rows[a - 1 : b] if (r["frame"] - a) % p]
        group.update(
            drawings=len(starts),
            held_busy=round(float(np.median([r["busy"] for r in holds])), 3),
            starts=starts,
        )
        if group["held_busy"] > 0.08:
            candidates.append((group["held_busy"], a, b))
    return {
        "barriers": sorted(barriers),
        "cadences": [r for r in runs if "drawings" in r],
        "mixed_motion_review": [list(v[1:]) for v in sorted(candidates, reverse=True)],
        "rows": rows,
    }


def timeline(report):
    lengths = {n: r["period"] for r in report["cadences"] for n in r["starts"]}
    n = 1
    while n <= len(report["rows"]):
        end = n + lengths.get(n, 1)
        yield list(range(n, end))
        n = end


def groups(report, first, last):
    if (
        type(first) is not int
        or type(last) is not int
        or not 1 <= first <= last <= len(report["rows"])
    ):
        raise ValueError("Range outside source")
    if any(first < n <= last for n in report["barriers"]):
        raise ValueError("Split the request at a candidate cut before packing.")
    result = [g for g in timeline(report) if first <= g[-1] and g[0] <= last]
    if result[0][0] != first or result[-1][-1] != last:
        raise ValueError(f"Select the full exposure. Try {result[0][0]} through {result[-1][-1]}.")
    return result


def inspect(folder, source, *, aggressive=False):
    source = source.resolve()
    sha = digest(source)
    info = media.index_video(source)
    with staging(folder) as root:
        thumbs = root / "thumbs"
        thumbs.mkdir()
        report = analyze(scan(source, info, thumbs))
        if len(report["rows"]) != info["count"] or sha != digest(source):
            raise ValueError("Source changed during analysis.")
        runs = list(timeline(report))

        def thumbnail(n):
            with Image.open(thumbs / f"{n}.jpg") as image:
                return np.asarray(image.convert("L"))

        hints = proposals(report, runs, aggressive=aggressive, thumbnail=thumbnail)
        report["aggressive"] = aggressive
        report.update(
            version=1,
            source=relative_source(folder, source),
            sha256=sha,
            video=info,
            proposals=hints,
            candidates=[
                h["first"] for h in sorted(hints, key=lambda v: -v["score"]) if h["candidate"]
            ],
        )
        save(report, root / "scan.json")
    return report
