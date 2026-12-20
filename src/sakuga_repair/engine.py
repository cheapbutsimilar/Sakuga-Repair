"""Build reviewable, source-bound candidates without modifying source media."""

from pathlib import Path

import cv2 as cv
import numpy as np
from PIL import Image

from . import media
from .exposures import groups
from .local import polish
from .masks import Mattes, mask_path
from .repair import apply_alpha, choose_donor, recover_detail
from .review import decisions
from .routing import same_shot
from .sheets import Returns, layers
from .sheets import verify_tile as verify_tile
from .storage import checked, child, digest, read, save, staging


def donor_candidates(report, g, span):
    lo = max(1, g[0] - span)
    hi = min(len(report["rows"]), g[-1] + span)
    skip = {
        n
        for r in report["cadences"]
        for a in r["starts"]
        if lo - r["period"] < a <= hi
        for n in range(a + 1, a + r["period"])
    }
    return [
        i for i in range(lo, hi + 1) if i not in g and i not in skip and same_shot(report, g[0], i)
    ]


def transfer(
    source, info, report, run, before, job, mode, matte, cv_polish, excluded, strength="normal"
):
    """Register one held feature, or register each background frame independently."""
    radius = job.get("radius", 6)
    if type(radius) is not int or not 1 <= radius <= 60:
        raise ValueError("Donor search must span 1 to 60 frames.")
    refs = [n for n in donor_candidates(report, run, radius) if n not in excluded]
    if "donor" in job:
        if job["donor"] not in refs:
            raise ValueError("Donor must be an eligible drawing in the same shot and radius.")
        refs = [job["donor"]]

    def references():
        for start in range(0, len(refs), 6):
            yield from media.grab(source, info, refs[start : start + 6]).items()

    after = {n: frame.copy() for n, frame in before.items()}
    active = {n: np.zeros(before[n].shape[:2], np.uint8) for n in run}
    details = []
    boxes = job.get("boxes", [None])
    if not boxes or (boxes == [None] and matte is None):
        raise ValueError("Save a foreground mask for full-layer transfer or specify a donor box.")
    for layer in layers(mode):
        eligible = None
        if matte is not None:
            eligible = matte if layer == "character" else 255 - matte
        for targets in [run] if layer == "character" else [[n] for n in run]:
            first = targets[0]
            for box in boxes:
                if box is not None and (len(box) != 4 or any(type(k) is not int for k in box)):
                    raise ValueError("Donor coordinates must be four integers.")
                patch, alpha, meta = choose_donor(
                    before[first], references(), box, strength=strength, matte=eligible
                )
                if "sigma" in job:
                    patch, alpha = recover_detail(before[first], patch, alpha, job["sigma"])
                if cv_polish:
                    patch = polish(patch)
                if eligible is not None:
                    alpha = np.minimum(alpha, eligible)
                if not alpha.any():
                    continue
                interior = alpha > min(127, int(alpha.max()) - 1)
                for n in targets:
                    if cv.absdiff(before[first], before[n])[interior].mean() > 8:
                        raise ValueError("Local feature moved during hold.")
                    after[n] = apply_alpha(after[n], patch, alpha)
                    active[n] = np.maximum(active[n], alpha)
                details.append(dict(layer=layer, target=first, box=box, **meta))
    return after, active, {"method": "detail" if "sigma" in job else "donor", "features": details}


def composite(before, run, mode, returns, mattes, cv_polish, *, local=False):
    tiles = []

    def replacement(layer, n):
        image = before[n]
        if not local:
            image, meta = returns.fetch(layer, n, image)
            tiles.append(meta)
        return polish(image) if cv_polish else image

    first = run[0]
    cel = replacement("character", first) if mode != "background" else before[first]
    matte, evidence = mattes.get(run, before, cel, allow_support=local)
    if local and mode != "background":
        # Reuse the correction, not the first frame's flat fills or compression noise.
        delta = cel.astype(np.int16) - before[first]
    after, active = {}, {}
    for n in run:
        if local and mode != "background":
            cel = np.clip(before[n] + delta, 0, 255).astype(np.uint8)
        if mode == "character":
            active[n] = matte
            after[n] = apply_alpha(before[n], cel, matte)
        elif mode == "background":
            active[n] = 255 - matte
            after[n] = apply_alpha(before[n], replacement("background", n), active[n])
        else:
            bg = replacement("background", n)
            after[n] = apply_alpha(bg, cel, matte)
            active[n] = np.full_like(matte, 255)
    return (
        after,
        active,
        dict(method="cv_polish" if local else "redraw", tiles=tiles, **evidence),
        matte,
    )


def record(root, plan, run, before, after, active, event, matte):
    changes = {}
    for n in run:
        diff = np.any(before[n] != after[n], axis=2)
        if np.any(diff & (active[n] == 0)):
            raise ValueError(f"Out-of-mask modification at F{n}")
        if diff.any():
            changes[n] = int(diff.sum())
    if not changes:
        raise ValueError("No pixels changed. Check the mask and returned tiles.")
    if matte is not None:
        path = root / f"{run[0]}-subject.png"
        Image.fromarray(matte).save(path)
        event["subject_sha256"] = digest(path)
    for n in changes:
        mask = root / f"{n}-matte.png"
        patch = root / f"{n}.png"
        Image.fromarray(active[n]).save(mask)
        Image.fromarray(after[n]).save(patch, compress_level=2)
        plan["patches"][str(n)] = digest(patch)
        plan["mattes"][str(n)] = digest(mask)
    event.update(
        frames=run,
        changed_pixels=changes,
        matte_fraction=round(float(np.mean([np.mean(active[n] > 0) for n in run])), 5),
    )
    plan["events"].append(event)


def draft(
    folder: Path,
    jobs: Path | None = None,
    name="draft",
    *,
    mode=None,
    models=None,
    cv_polish=False,
    first=None,
    last=None,
    from_review=False,
    donor_first=None,
    strength="normal",
):
    if strength not in ("normal", "aggressive"):
        raise ValueError("Invalid donor strength")
    source, info, report = checked(folder)
    review = {d["first"]: d for d in decisions(folder, report)["decisions"]}
    recipe = read(jobs) if jobs else {}
    if (
        recipe.get("version", 1) != 1
        or recipe.get("source_sha256", report["sha256"]) != report["sha256"]
    ):
        raise ValueError("Jobs do not match the scanned source or format.")
    mode = mode or recipe.get("mode", "character")
    layers(mode)
    if "mode" in recipe and recipe["mode"] != mode and recipe.get("sheets"):
        raise ValueError("Requested mode differs from packed sheets. Repack first.")
    returns = Returns(jobs.parent if jobs else folder, recipe, report, mode)
    mattes = Mattes(folder, returns.masks, models)
    work = {}

    def queue(run, method, job):
        if run[0] in work:
            raise ValueError("Overlapping jobs are not allowed.")
        item = review.get(run[0])
        if item and (
            item["label"] in ("keep", "occlusion", "unsure")
            or (method != "polish" and method != item["label"])
            or (method == "donor" and item.get("boxes") and item["boxes"] != job.get("boxes"))
        ):
            raise ValueError(f"Job conflicts with the review decision for F{run[0]}.")
        work[run[0]] = (run, method, job)

    donors = list(recipe.get("donors", []))
    if from_review:
        donors.extend(
            d
            for d in review.values()
            if d["label"] == "donor" and (donor_first is None or donor_first == d["first"])
        )
    for job in donors:
        runs = groups(report, job["first"], job["last"])
        if len(runs) != 1:
            raise ValueError("Select one whole drawing per donor transfer.")
        queue(runs[0], "donor", job)
    for run in returns.runs.values():
        queue(run, "redraw", None)
    if first is not None or last is not None:
        if not cv_polish or first is None or last is None:
            raise ValueError("Supply --cv-polish and both ends of the exposure range.")
        for run in groups(report, first, last):
            queue(run, "polish", None)
    if not work:
        raise ValueError("No jobs. Supply a recipe, --from-review or a CV range.")
    # Do not copy damaged, occluded or pending drawings into another repair.
    excluded = set(work)
    for hint in report["proposals"]:
        item = review.get(hint["first"])
        if (item and (item["label"] != "keep" or item["route"] == "smear_preserve")) or (
            not item and (hint["candidate"] or hint["route"] == "smear_preserve")
        ):
            excluded.add(hint["first"])
    plan = {
        "version": 1,
        "sha256": report["sha256"],
        "mode": mode,
        "cv_polish": cv_polish,
        "strength": strength,
        "patches": {},
        "mattes": {},
        "events": [],
        "rejected": [],
    }
    with staging(child(folder, name)) as root:
        for run, method, job in work.values():
            before = media.grab(source, info, run)
            try:
                if method == "donor":
                    matte = None
                    evidence = {}
                    if (
                        not job.get("boxes")
                        or mode != "character"
                        or run[0] in returns.masks
                        or mask_path(folder, run[0]).exists()
                    ):
                        matte, evidence = mattes.get(run, before, before[run[0]])
                    after, active, meta = transfer(
                        source,
                        info,
                        report,
                        run,
                        before,
                        job,
                        mode,
                        matte,
                        cv_polish,
                        excluded,
                        strength,
                    )
                    meta.update(evidence, boxes=job.get("boxes", []), strength=strength)
                else:
                    after, active, meta, matte = composite(
                        before, run, mode, returns, mattes, cv_polish, local=method == "polish"
                    )
                meta["decision"] = review.get(run[0])
                meta["mode"] = mode
                record(root, plan, run, before, after, active, meta, matte)
            except ValueError as exc:
                plan["rejected"].append({"frames": run, "reason": str(exc)})
        save(plan, root / "review.json")
    return plan
