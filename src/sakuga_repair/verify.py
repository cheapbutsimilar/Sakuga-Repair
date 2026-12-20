"""Verify the final decode, not a prediction based on how many jobs were submitted."""

from pathlib import Path

import numpy as np

from . import media
from .exposures import groups
from .masks import mask_path
from .review import decisions
from .storage import checked, child, digest, inside, load_mask, load_rgb, read, save


def check_active_mask(folder, root, event, info):
    """A saved project mask must agree with the candidate about to be published."""
    if event.get("mask_source") == "recipe":
        return
    first = event["frames"][0]
    current = mask_path(folder, first)
    if not current.is_file():
        if event.get("mask_source") != "project":
            return
    elif event.get("subject_sha256"):
        # Export stays valid when the editor re-encodes the same alpha values.
        shape = info["height"], info["width"]
        original = inside(root, f"{first}-subject.png")
        if np.array_equal(load_mask(current, shape), load_mask(original, shape)):
            return
    raise ValueError(f"Project mask changed at F{first}. Draft again before exporting.")


def candidates(folder, name, report, only=None, *, exporting=False):
    root = child(folder, name)
    plan = read(inside(root, "review.json"))
    if plan.get("version") != 1 or plan["sha256"] != report["sha256"] or not plan["patches"]:
        raise ValueError("No matching candidates.")
    if exporting and plan["rejected"] and not only:
        raise ValueError(
            "Unresolved rejections. Review the draft and use --only for approved groups."
        )
    if only is not None and (not only or any(type(n) is not int for n in only)):
        raise ValueError("Choose at least one exposure start frame.")
    selected = set(only or [])
    events = {e["frames"][0]: e for e in plan["events"]}
    if selected - events.keys():
        raise ValueError("Approve by the first frame of an accepted exposure.")
    allowed = set()
    reviews = {d["first"]: d for d in decisions(folder, report)["decisions"]} if exporting else {}
    for first, event in events.items():
        if selected and first not in selected:
            continue
        run = event["frames"]
        if groups(report, first, run[-1]) != [run]:
            raise ValueError("Draft contains a partial exposure.")
        review = reviews.get(first, {})
        label = review.get("label")
        if label and (
            label in ("keep", "occlusion", "unsure")
            or (event["method"] in ("donor", "detail") and label != "donor")
            or (event["method"] == "redraw" and label != "redraw")
        ):
            raise ValueError(f"Review now protects or reroutes F{first}. Draft again.")
        if (
            event["method"] in ("donor", "detail")
            and review.get("boxes")
            and "boxes" in event
            and event["boxes"] != review["boxes"]
        ):
            raise ValueError(f"Donor boxes changed at F{first}. Draft again.")
        if (
            event.get("subject_sha256")
            and digest(inside(root, f"{first}-subject.png")) != event["subject_sha256"]
        ):
            raise ValueError("Subject mask changed after draft.")
        if exporting:
            check_active_mask(folder, root, event, report["video"])
        allowed.update(run)
    patches = {}
    for key, sha in plan["patches"].items():
        n = int(key)
        if n not in allowed:
            if selected:
                continue
            raise ValueError("Patch outside accepted exposures.")
        path = inside(root, f"{n}.png")
        mask = inside(root, f"{n}-matte.png")
        if digest(path) != sha or digest(mask) != plan["mattes"][key]:
            raise ValueError(f"Patch or matte changed after review at F{n}.")
        patches[n] = path
    if not patches:
        raise ValueError("No matching patches.")
    return root, patches


def pixels(source, info, video, out, root, patches, only):
    changed = {}
    for n, (a, b) in enumerate(
        zip(media.decoded(source, info), media.decoded(video, out), strict=True), 1
    ):
        before, after = media.rgb(a, info), media.rgb(b, out)
        if np.array_equal(before, after):
            if n in patches:
                raise ValueError(f"Missing edit at F{n}")
            continue
        if n not in patches:
            raise ValueError(f"Unexpected edit at F{n}")
        diff = np.any(before != after, axis=2)
        alpha = load_mask(inside(root, f"{n}-matte.png"), before.shape)
        if np.any(diff & (alpha == 0)):
            raise ValueError(f"Change outside matte at F{n}")
        if not np.array_equal(after, load_rgb(patches[n])):
            raise ValueError(f"Master differs from candidate at F{n}")
        changed[str(n)] = int(diff.sum())
    if set(map(int, changed)) != set(patches):
        raise ValueError("Unexpected set of patched frames.")
    return {
        "version": 1,
        "source_sha256": digest(source),
        "sha256": digest(video),
        "master": video.name,
        "review_sha256": digest(root / "review.json"),
        "only": list(only or []),
        "frames": info["count"],
        "rate": info["rate"],
        "unchanged_frames": info["count"] - len(changed),
        "changed_pixels": changed,
        "changed_outside_mattes": 0,
        "verified_pts": True,
        "verified_audio": True,
        "audio_tracks": len(info["audio"]),
    }


def validate(folder: Path, video: Path, name="draft", only=None):
    if video.suffix.lower() != ".mov":
        raise ValueError("Only a lossless MOV can receive a pixel verification report.")
    source, _, report = checked(folder)
    root, patches = candidates(folder, name, report, only)
    info = media.index_video(source)
    out = media.verify_output(video, info, source)
    result = pixels(source, info, video, out, root, patches, only)
    save(result, root / "verified.json")
    return result


def export(folder: Path, output: Path, name="draft", only=None):
    source, _, report = checked(folder)
    root, patches = candidates(folder, name, report, only, exporting=True)
    info = media.index_video(source)
    if output.suffix.lower() == ".mp4":
        media.splice(source, info, patches, output)
        return {
            "preview": output.name,
            "lossless": False,
            "verified_pts": True,
            "verified_audio": True,
        }

    def check(path, out):
        data = pixels(source, info, path, out, root, patches, only)
        if report["sha256"] != data["source_sha256"]:
            raise ValueError("Source changed during export.")
        return data

    result = media.splice(source, info, patches, output, validate=check)
    save(result, root / "verified.json")
    return result
