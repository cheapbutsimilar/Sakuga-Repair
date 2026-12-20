"""Candidate generation on a held, screen-registered drawing. Image arrays use RGB."""

import cv2 as cv
import numpy as np


def gray(im):
    return cv.cvtColor(im, cv.COLOR_RGB2GRAY)


def apply_alpha(src, replacement, mask):
    a = mask[:, :, None].astype(np.float32) / 255
    return np.rint(src * (1 - a) + replacement * a).clip(0, 255).astype("uint8")


def affine_ok(matrix, aggressive):
    if not np.isfinite(matrix).all() or np.linalg.det(matrix[:, :2]) <= 0:
        return False
    high, low = np.linalg.svd(matrix[:, :2], compute_uv=False)
    if aggressive:
        return high <= 1.75 and low >= 0.52 and high / low <= 1.48
    return high <= 1.50 and low >= 0.64 and high / low <= 1.22


def layer_patch(src, ref, matte, limit, aggressive):
    """Register on the eligible layer only. Preserve uncovered edges on camera moves."""
    if ref.shape != src.shape or matte.shape != src.shape[:2]:
        raise ValueError("Check donor or mask format")
    x, y, w, h = cv.boundingRect(matte)
    if min(w, h) < 16:
        raise ValueError("Insufficient layer extent for alignment")
    roi = np.s_[y : y + h, x : x + w]
    scale = min(1, 512 / max(w, h))
    size = (max(1, round(w * scale)), max(1, round(h * scale)))

    def small(im):
        return cv.resize(gray(im[roi]), size, interpolation=cv.INTER_AREA)

    a, b = small(src), small(ref)
    mask = cv.resize(matte[roi], size, interpolation=cv.INTER_AREA)
    valid = mask > 127
    if valid.sum() < 64 or a[valid].std() < 6 or b[valid].std() < 6:
        raise ValueError("Insufficient layer texture for alignment")

    def signal(image):
        return np.where(valid, image - image[valid].mean(), 0).astype(np.float32)

    shift, _ = cv.phaseCorrelate(signal(a), signal(b))
    identity = np.eye(2, 3, dtype=np.float32)
    translated = identity.copy()
    translated[:, 2] = shift
    options = [identity, translated]
    # ECC takes the mask in input coordinates. Estimate ref -> src, then invert.
    try:
        _, reverse = cv.findTransformECC(
            b,
            a,
            cv.invertAffineTransform(translated),
            cv.MOTION_AFFINE,
            (cv.TERM_CRITERIA_COUNT | cv.TERM_CRITERIA_EPS, 30, 1e-5),
            mask,
            5,
        )
        options.append(cv.invertAffineTransform(reverse))
    except cv.error:
        pass

    best = None
    corners = np.float32([[0, 0, 1], [size[0], 0, 1], [0, size[1], 1], [*size, 1]])
    for matrix in options:
        if not affine_ok(matrix, aggressive):
            continue
        displacement = np.linalg.norm(corners @ (matrix - identity).T, axis=1).max()
        if displacement > (0.42 if aggressive else 0.22) * max(size):
            continue
        support = cv.warpAffine(
            np.ones_like(b), matrix, size, flags=cv.WARP_INVERSE_MAP | cv.INTER_NEAREST
        )
        overlap = valid & (support > 0)
        if overlap.sum() < valid.sum() * (0.65 if aggressive else 0.82):
            continue
        sample = cv.warpAffine(b, matrix, size, flags=cv.WARP_INVERSE_MAP | cv.INTER_LINEAR)
        score = float(cv.matchTemplate(sample[overlap], a[overlap], cv.TM_CCOEFF_NORMED)[0, 0])
        if np.isfinite(score) and score >= limit and (best is None or score > best[0]):
            best = score, matrix
    if best is None:
        raise ValueError("No compatible layer donor")
    score, matrix = best
    # Restore native source coordinates, including the cropped layer origin.
    basis = np.array(
        [[size[0] / w, 0, -x * size[0] / w], [0, size[1] / h, -y * size[1] / h], [0, 0, 1]]
    )
    m = (np.linalg.inv(basis) @ np.vstack([matrix, [0, 0, 1]]) @ basis)[:2]
    full = (src.shape[1], src.shape[0])
    patch = cv.warpAffine(
        ref, m, full, flags=cv.WARP_INVERSE_MAP | cv.INTER_CUBIC, borderMode=cv.BORDER_REPLICATE
    )
    covered = cv.warpAffine(
        np.full_like(matte, 255), m, full, flags=cv.WARP_INVERSE_MAP | cv.INTER_NEAREST
    )
    return patch, np.minimum(matte, covered), {"similarity": round(score, 4), "map": m.tolist()}


def donor_patch(src, ref, box=None, limit=None, *, strength="normal", matte=None):
    """Look for one intact drawing nearby in scale and location.

    'box' bounds a feature in *target* pixels. Use the source as geometry.
    A matched donor supplies one coherent ink contour. No 50/50 flow blend.
    """
    if strength not in ("normal", "aggressive"):
        raise ValueError("Invalid donor strength")
    aggressive = strength == "aggressive"
    if limit is None:
        limit = 0.59 if aggressive else 0.83
    if box is None:
        if matte is None:
            raise ValueError("Supply a saved mask or an explicit donor box.")
        return layer_patch(src, ref, matte, limit, aggressive)
    x, y, w, h = box
    H, W = src.shape[:2]
    if ref.shape != src.shape or min(w, h) < 16 or x < 0 or y < 0 or x + w > W or y + h > H:
        raise ValueError("Check target coordinates or donor format")
    a, b = gray(src), gray(ref)
    target = a[y : y + h, x : x + w]
    if target.std() < 6:
        raise ValueError("Insufficient structure for automatic alignment")
    left, top = max(0, x - w), max(0, y - h)
    sample = b[top : y + 2 * h, left : x + 2 * w]
    best = None
    for scale in np.linspace(0.55, 1.65, 45) if aggressive else np.linspace(0.72, 1.34, 25):
        u, v = round(w * scale), round(h * scale)
        if sample.shape[1] < u or sample.shape[0] < v:
            continue
        scores = cv.matchTemplate(
            sample,
            cv.resize(target, (u, v), interpolation=cv.INTER_AREA),
            cv.TM_CCOEFF_NORMED,
        )
        _, score, _, (nx, ny) = cv.minMaxLoc(scores)
        if best is None or score > best[0]:
            best = score, np.float32([[u / w, 0, nx + left], [0, v / h, ny + top]])
    if best is None or best[0] < limit - 0.08:
        raise ValueError("No compatible local donor")
    m = best[1].copy()
    # ECC refines the target-to-donor map when the eye or another feature tilts.
    try:
        m[:, 2] -= [left, top]
        _, m = cv.findTransformECC(
            target,
            sample,
            m,
            cv.MOTION_AFFINE,
            (cv.TERM_CRITERIA_COUNT | cv.TERM_CRITERIA_EPS, 35, 1e-5),
            None,
            5,
        )
        m[:, 2] += [left, top]
    except cv.error:
        m = best[1]
    sample = cv.warpAffine(ref, m, (w, h), flags=cv.WARP_INVERSE_MAP | cv.INTER_CUBIC)
    score = float(cv.matchTemplate(gray(sample), target, cv.TM_CCOEFF_NORMED)[0, 0])
    corners = np.float32([[0, 0, 1], [w - 1, 0, 1], [0, h - 1, 1], [w - 1, h - 1, 1]])
    pts = corners @ m.T
    offset = np.linalg.norm(pts - corners @ best[1].T, axis=1).max()
    if (
        not np.isfinite(score)
        or score < limit
        or not affine_ok(m, aggressive)
        or offset > (0.42 if aggressive else 0.22) * max(w, h)
        or pts.min() < 0
        or pts[:, 0].max() >= W
        or pts[:, 1].max() >= H
    ):
        raise ValueError("Unsupported donor geometry")
    # A soft rectangular interior permits full replacement of long, thin lines.
    iy, ix = np.indices((h, w))
    border = np.minimum(np.minimum(ix, w - 1 - ix) / w, np.minimum(iy, h - 1 - iy) / h)
    rim = border < 0.08
    delta = np.median(src[y : y + h, x : x + w][rim].astype("float32") - sample[rim], axis=0)
    sample = (sample + delta.clip(-12, 12)).clip(0, 255).astype("uint8")
    mask = np.zeros((H, W), np.uint8)
    mask[y : y + h, x : x + w] = np.uint8(np.clip((border - 0.015) / 0.135, 0, 1) * 255)
    output = src.copy()
    output[y : y + h, x : x + w] = sample
    return output, mask, {"similarity": round(score, 4), "map": m.tolist()}


def choose_donor(src, refs, box=None, limit=None, *, strength="normal", matte=None):
    if limit is None:
        limit = 0.56 if strength == "aggressive" else 0.79
    winner = None
    for n, ref in refs.items() if isinstance(refs, dict) else refs:
        try:
            patch, mask, score = donor_patch(src, ref, box, limit, strength=strength, matte=matte)
        except ValueError:
            continue
        if winner is None or score["similarity"] > winner[2]["similarity"]:
            winner = patch, mask, dict(donor=n, **score)
    if winner is None:
        raise ValueError("No compatible donor. Keep original or queue for redraw.")
    return winner


def recover_detail(src, patch, alpha, sigma):
    """For a known softening kernel, replace only the lost band.

    Downweight local disagreement after simulating the same degradation on the donor.
    The forward check cannot establish correct anatomy, so this is for blur only.
    """
    if not 0 < sigma <= 24:
        raise ValueError("Blur radius outside (0,24]")
    soft = cv.GaussianBlur(patch, (0, 0), sigma)
    residual = cv.absdiff(src, soft).mean(axis=2).astype("float32")
    discrepancy = cv.GaussianBlur(residual, (0, 0), max(1, sigma * 0.5))
    weight = np.exp(-np.square(discrepancy / 16))
    detail = (src.astype("float32") + patch - soft).clip(0, 255).astype("uint8")
    return detail, np.minimum(alpha, np.rint(alpha * weight).astype("uint8"))


def keep_components(binary, min_area):
    _n, labels, stats, _ = cv.connectedComponentsWithStats(binary.astype("uint8"))
    keep = stats[:, 4] >= min_area
    keep[0] = False
    return keep[labels].astype("uint8")


def held_support(frames):
    if len(frames) < 2:
        raise ValueError("No repeated exposure. Supply a mask or select another drawing.")
    delta = np.maximum.reduce([cv.absdiff(x, frames[0]) for x in frames[1:]])
    motion = cv.blur(delta.max(axis=2), (7, 7))
    stable = cv.morphologyEx(
        (motion < 15).astype("uint8"), cv.MORPH_OPEN, np.ones((7, 7), np.uint8)
    )
    stable = keep_components(stable, 0.001 * stable.size)
    if stable.mean() < 0.012 or stable.mean() > 0.69 or (motion > 24).mean() < 0.11:
        raise ValueError("No reliable held layer over a moving background. Supply a mask.")
    return stable


class Segmenter:
    def __init__(self, folder):
        if folder is None or not all(
            (folder / f"sam2_hiera_tiny.{part}.onnx").is_file() for part in ("encoder", "decoder")
        ):
            raise ValueError("Supply a character mask or configure SAM 2 Tiny with --models.")
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise ValueError("Install the sam extra or use an artist mask.") from exc

        options = ort.SessionOptions()
        options.intra_op_num_threads = 5
        options.log_severity_level = 3
        self.enc, self.dec = [
            ort.InferenceSession(
                str(folder / ("sam2_hiera_tiny." + p + ".onnx")),
                options,
                providers=["CPUExecutionProvider"],
            )
            for p in ["encoder", "decoder"]
        ]

    def encode(self, img):
        self.h, self.w = img.shape[:2]
        v = cv.resize(img, (1024, 1024)).astype(np.float32)
        v = (v / 255 - np.float32([0.485, 0.456, 0.406])) / np.float32([0.229, 0.224, 0.225])
        self.embed = dict(
            zip(
                (t.name for t in self.enc.get_outputs()),
                self.enc.run(None, {"image": cv.dnn.blobFromImage(v)}),
                strict=True,
            )
        )

    def query(self, points):
        xy = np.float32(points).reshape(1, -1, 2)
        coords = xy * np.float32([1024 / self.w, 1024 / self.h])
        data = {
            "point_coords": coords,
            "point_labels": np.ones(coords.shape[:2], np.float32),
            "mask_input": np.zeros((1, 1, 256, 256), np.float32),
            "has_mask_input": np.zeros(1, np.float32),
        }
        masks, scores = self.dec.run(None, self.embed | data)
        return np.stack([cv.resize(q, (self.w, self.h)) > 0 for q in masks[0]]), scores[0]

    def click(self, image, x, y):
        self.encode(image)
        masks, scores = self.query([(x, y)])
        for i in np.argsort(scores)[::-1]:
            if masks[i, y, x] and 0 < masks[i].mean() < 0.98 and scores[i] >= 0.45:
                return masks[i].astype(np.uint8) * 255
        raise ValueError("SAM 2 could not isolate this point. Try the brush.")

    def select(self, img, stable, peaks, original=None):
        self.encode(img)
        best = None
        for k in sorted({min(i, len(peaks)) for i in (1, 2, 4)}):
            masks, scores = self.query(peaks[:k])
            for mask, iou in zip(masks, scores, strict=True):
                if not 0.01 < mask.mean() < 0.6 or iou < 0.50:
                    continue
                if original is not None:
                    iou_source = np.count_nonzero(mask & original) / max(
                        1, np.count_nonzero(mask | original)
                    )
                    if iou_source < 0.52:
                        continue
                dice = 2 * np.count_nonzero(mask & stable) / (stable.sum() + mask.sum())
                dilated = cv.dilate(mask.astype("uint8"), np.ones((25, 25), np.uint8))
                recall = np.count_nonzero(dilated & stable) / stable.sum()
                value = float(0.45 * iou + 0.20 * dice + 0.35 * recall)
                if best is None or value > best[0]:
                    best = (value, mask)
        if best is None or best[0] < 0.51:
            raise ValueError("Subject separation uncertain. Supply an artist mask.")
        clean = keep_components(best[1], 0.001 * stable.size)
        # Close pinholes while preserving the negative space between limbs.
        clean = 1 - keep_components(1 - clean, 0.0006 * stable.size)
        return cv.morphologyEx(clean, cv.MORPH_CLOSE, np.ones((9, 9), np.uint8)), round(best[0], 4)


def automatic_matte(frames, clean, segmenter):
    """Use pixels invariant across an exposure to prompt SAM on both drawings.
    The union is important. The new outline can reveal parts of the corrupt one.
    """
    h, w = clean.shape[:2]
    stable = held_support(frames)
    delta = np.maximum.reduce([cv.absdiff(x, frames[0]) for x in frames[1:]])
    core = cv.blur(delta.max(axis=2), (5, 5)) < 9
    rim = max(2, round(h / 60))
    core[:rim] = core[-rim:] = False
    core[:, :rim] = core[:, -rim:] = False
    dist = cv.distanceTransform(core.astype("uint8"), cv.DIST_L2, 5)
    peaks = []
    for _ in range(4):
        _, val, _, p = cv.minMaxLoc(dist)
        if val < max(4, h * 0.023):
            break
        cv.circle(dist, p, round(0.18 * h), 0, -1)
        peaks.append(p)
    if not peaks:
        raise ValueError("No stable subject to track")
    old, p = segmenter.select(frames[0], stable, peaks)
    new, q = segmenter.select(clean, stable, peaks, old)
    overlap = np.sum(new & old) / max(1, np.sum(new | old))
    if overlap < 0.52:
        raise ValueError(f"Redraw shape drift, overlap {overlap:.2f}. Inspect pose and mask.")
    cover = np.maximum(new, old)
    # Include stable contour fragments bordering the detected layers.
    fringe = stable & cv.dilate(cover, np.ones((21, 21), np.uint8))
    reach = round(w / 18)
    limit = stable & cv.dilate(cover, np.ones((2 * reach + 1,) * 2, np.uint8))
    # Reconstruct connected, persistent remnants such as a wider heel in the old cel.
    for _ in range(reach // 4):
        fringe = cv.dilate(fringe, np.ones((9, 9), np.uint8)) & limit
    cover |= fringe
    pad = max(2, round(h * 0.009))
    cover = cv.dilate(cover, cv.getStructuringElement(cv.MORPH_ELLIPSE, (pad * 2 + 1,) * 2))
    matte = cv.GaussianBlur(cover * 255, (0, 0), pad * 0.48)
    return matte, {
        "seeds": peaks,
        "original_score": p,
        "redraw_score": q,
        "overlap": round(float(overlap), 4),
    }


def tile(grid, index, shape, layout=(2, 2)):
    rows, cols = layout
    h, w = shape[:2]
    H, W = grid.shape[:2]
    if not 0 <= index < rows * cols or abs((W / cols) / (H / rows) / (w / h) - 1) > 0.025:
        raise ValueError("Sheet geometry differs from source")
    y, x = divmod(index, cols)
    region = grid[
        round(y * H / rows) : round((y + 1) * H / rows),
        round(x * W / cols) : round((x + 1) * W / cols),
    ]
    # One-pixel mixed boundaries are common on odd-sized model returns.
    region = region.copy()
    if region.shape[0] < 8 or region.shape[1] < 8:
        raise ValueError("Sheet cells too small")
    if (H, W) == (h * rows, w * cols):
        return region
    if y:
        region[0] = region[1]
    if x:
        region[:, 0] = region[:, 1]
    if y + 1 < rows:
        region[-1] = region[-2]
    if x + 1 < cols:
        region[:, -1] = region[:, -2]
    return cv.resize(region, (w, h), interpolation=cv.INTER_CUBIC)
