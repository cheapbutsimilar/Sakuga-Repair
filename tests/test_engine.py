from pathlib import Path

import numpy as np
import pytest
from conftest import CEL, H, W, artist, video
from PIL import Image

from sakuga_repair import media
from sakuga_repair.actions import set_mask
from sakuga_repair.cli import main
from sakuga_repair.engine import draft
from sakuga_repair.exposures import inspect
from sakuga_repair.masks import mask_path, save_mask
from sakuga_repair.repair import choose_donor
from sakuga_repair.review import decide
from sakuga_repair.sheets import pack
from sakuga_repair.storage import checked, digest, load_mask, load_rgb, read, save
from sakuga_repair.verify import export, validate


@pytest.mark.parametrize(
    ("mode", "counts"), [("character", [3]), ("background", [4, 2]), ("both", [3, 4, 2])]
)
def test_layer_sheets_and_actual_master(masked, mode, counts):
    folder = masked
    source, info, _ = checked(folder)
    original_hash = digest(source)
    recipe = pack(folder, 7, 12, mode=mode)
    base = folder / "redraw"
    assert [len(p["exposures"]) for p in recipe["sheets"]] == counts
    assert all(load_rgb(base / p["input"]).shape == (H * 2, W * 2, 3) for p in recipe["sheets"])
    artist(base, recipe)
    plan = draft(folder, base / "jobs.json")
    assert not plan["rejected"] and len(plan["patches"]) == 6
    before = media.grab(source, info, [7, 8])
    mask = load_mask(mask_path(folder, 7), (H, W)) > 0
    for n in before:
        after = load_rgb(folder / "draft" / f"{n}.png")
        expected = before[n].copy()
        if mode != "background":
            expected[mask, 0] = np.minimum(expected[mask, 0], 240) + 10
        if mode != "character":
            expected[~mask, 1] = np.minimum(expected[~mask, 1], 240) + 10
        assert np.array_equal(after, expected)
    assert not np.array_equal(
        load_rgb(folder / "draft/7.png")[~mask], load_rgb(folder / "draft/8.png")[~mask]
    )
    output = folder / "master.mov"
    report = export(folder, output)
    assert report["unchanged_frames"] == 12 and report["changed_outside_mattes"] == 0
    assert report["verified_pts"] and report["verified_audio"]
    assert validate(folder, output) == report
    assert digest(source) == original_hash
    with pytest.raises(FileExistsError):
        export(folder, output)


def test_donor_uses_reviewed_region_and_another_pose(job):
    decide(job, 7, 8, "donor", "same eye", boxes=[[60, 26, 64, 56]])
    result = draft(job, from_review=True)
    assert result["rejected"] == []
    assert result["events"][0]["features"][0]["donor"] in (1, 2, 13)
    before = media.grab(*checked(job)[:2], [7])[7]
    after = load_rgb(job / "draft/7.png")
    assert np.array_equal(before[:26], after[:26])
    assert np.any(before[CEL] != after[CEL])


def test_one_page_return_and_manual_mask(job):
    base = job / "redraw"
    recipe = pack(job, 7, 8)
    artist(base, recipe)
    (base / recipe["sheets"][0]["file"]).rename(base / "return.png")
    mask = np.zeros((H, W), np.uint8)
    mask[CEL] = 255
    Image.fromarray(mask).save(base / "mask.png")
    recipe["sheets"][0]["masks"] = {"7": "mask.png"}
    save(recipe, base / "jobs.json")
    plan = draft(job, base / "jobs.json")
    assert plan["rejected"] == []
    assert plan["events"][0]["manual_mask"] == "mask.png"
    assert plan["events"][0]["mask_source"] == "recipe"
    save_mask(job, 7, 255 - mask)
    # The recipe explicitly chose its own mask.
    assert export(job, job / "external.mov")["unchanged_frames"] == 16


def test_mask_change_requires_new_draft_only_for_future_exports(masked):
    draft(masked, cv_polish=True, first=7, last=10)
    original = masked / "original.mov"
    old = export(masked, original)
    current = mask_path(masked, 7)
    mask = load_mask(current, (H, W))
    save_mask(masked, 7, 255 - mask)
    with pytest.raises(ValueError, match="Project mask changed at F7"):
        export(masked, masked / "stale.mov")
    assert validate(masked, original) == old
    assert export(masked, masked / "other.mov", only=[9])["unchanged_frames"] == 16
    current.unlink()
    with pytest.raises(ValueError, match="Project mask changed"):
        export(masked, masked / "stale.mov", only=[7])
    assert not (masked / "stale.mov").exists()
    Image.fromarray(mask).save(current, compress_level=0)
    assert export(masked, masked / "same.mov", only=[7])["unchanged_frames"] == 16


def test_donor_draft_rechecks_boxes_and_new_matte(job):
    decide(job, 7, 8, "donor", "eye", boxes=[[60, 26, 64, 56]])
    assert not draft(job, from_review=True)["rejected"]
    decide(job, 7, 8, "donor", "eye", boxes=[[62, 26, 64, 56]], replace=True)
    with pytest.raises(ValueError, match="Donor boxes changed"):
        export(job, job / "stale.mov")
    jobs = job / "jobs.json"
    save({"donors": [{"first": 7, "last": 8, "boxes": [[60, 26, 64, 56]]}]}, jobs)
    with pytest.raises(ValueError, match="conflicts"):
        draft(job, jobs, name="old-box")
    decide(job, 7, 8, "donor", "eye", boxes=[[60, 26, 64, 56]], replace=True)
    set_mask(job, 7, point=(63, 28))
    with pytest.raises(ValueError, match="Project mask changed"):
        export(job, job / "stale.mov")
    assert not (job / "stale.mov").exists()


def test_no_sam_no_unmasked_redraw(job):
    recipe = pack(job, 7, 8)
    artist(job / "redraw", recipe)
    result = draft(job, job / "redraw/jobs.json")
    assert not result["patches"]
    assert "SAM 2" in result["rejected"][0]["reason"]
    with pytest.raises(ValueError, match="No matching"):
        export(job, job / "master.mov")


def test_first_exposure_inferred_and_click(job):
    data = set_mask(job, 1, point=(63, 28))
    assert data["method"] == "connected_color" and (data["first"], data["last"]) == (1, 2)
    with pytest.raises(ValueError, match="replace"):
        set_mask(job, 1, point=(10, 10))
    with pytest.raises(ValueError, match="first"):
        set_mask(job, 8, point=(10, 10))
    with pytest.raises(ValueError, match="point"):
        set_mask(job, 7, point=(-1, 10))


def test_partial_sheets_rejected_before_write(job):
    for mode in ("character", "background", "both"):
        with pytest.raises(ValueError, match="full exposure"):
            pack(job, 8, 8, mode=mode)
        assert not (job / "redraw").exists()
    recipe = pack(job, 7, 12, mode="both")
    file = job / "redraw/jobs.json"
    recipe["sheets"].pop()
    save(recipe, file)
    with pytest.raises(ValueError, match="Incomplete"):
        draft(job, file)
    assert not (job / "draft").exists()


def test_legacy_partial_and_duplicate_map(job):
    file = job / "input.json"
    page = {"first": 8, "last": 8, "file": "missing.png"}
    save({"sheets": [page]}, file)
    with pytest.raises(ValueError, match="full exposure"):
        draft(job, file)
    page.update(first=7)
    save({"sheets": [page, page]}, file)
    with pytest.raises(ValueError, match="Duplicate"):
        draft(job, file)
    page.update(file="../bad.png")
    save({"sheets": [page]}, file)
    with pytest.raises(ValueError, match="escapes"):
        draft(job, file)
    save({"source_sha256": "bad", "sheets": [page]}, file)
    with pytest.raises(ValueError, match="do not match"):
        draft(job, file)


def test_verify_patch_matte_and_source_integrity(masked):
    folder = masked
    plan = draft(folder, cv_polish=True, first=7, last=10)
    assert not plan["rejected"]
    master = folder / "original.mov"
    audit = export(folder, master, only=[7])
    assert audit["unchanged_frames"] == 16
    assert validate(folder, master, only=[7]) == audit
    with pytest.raises(ValueError, match="Missing edit"):
        validate(folder, master)
    with pytest.raises(ValueError, match="Unexpected edit"):
        validate(folder, master, only=[9])
    with pytest.raises(ValueError, match="Approve"):
        export(folder, folder / "select.mov", only=[8])
    decide(folder, 7, 8, "keep", "protected")
    with pytest.raises(ValueError, match="protects"):
        export(folder, folder / "later.mov")
    for file in ("9.png", "9-matte.png", "9-subject.png"):
        path = folder / "draft" / file
        contents = path.read_bytes()
        path.write_bytes(contents + b"X")
        with pytest.raises(ValueError, match="changed"):
            export(folder, folder / "other.mov", only=[9])
        path.write_bytes(contents)
    assert not (folder / "other.mov").exists()


def test_tampered_outside_mask_cannot_be_published(masked):
    plan = draft(masked, cv_polish=True, first=7, last=8)
    root = masked / "draft"
    path = root / "7.png"
    patch = load_rgb(path).copy()
    patch[0, 0] ^= 255
    Image.fromarray(patch).save(path)
    plan["patches"]["7"] = digest(path)
    save(plan, root / "review.json")
    with pytest.raises(ValueError, match="outside matte"):
        export(masked, masked / "bad.mov")
    assert not (masked / "bad.mov").exists()
    assert not (root / "verified.json").exists()


def test_preview_is_not_a_master(masked):
    draft(masked, cv_polish=True, first=7, last=8)
    path = masked / "preview.mp4"
    assert not export(masked, path)["lossless"]
    assert not (masked / "draft/verified.json").exists()
    with pytest.raises(ValueError, match="lossless"):
        validate(masked, path)


def test_nonuniform_timestamps_and_audio(tmp_path: Path):
    base = video(tmp_path / "base.mov", variable=True)
    source = tmp_path / "take.mov"
    media.ff(
        "ffmpeg",
        "-nostdin",
        "-i",
        base,
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=523:duration=1",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        source,
    )
    info = media.index_video(source)
    assert len(set(np.diff(info["pts"]))) > 1
    out = tmp_path / "master.mov"
    media.splice(source, info, {}, out)
    result = media.verify_output(out, info, source)
    assert result["count"] == 18 and len(result["audio"]) == 1
    assert np.array_equal(media.grab(out, result, [17])[17], media.grab(source, info, [17])[17])
    with pytest.raises(ValueError, match="Audio"):
        media.verify_output(base, info, source)
    with pytest.raises(ValueError, match="timestamps"):
        media.verify_output(out, {**info, "tail": info["tail"] + 1}, source)


def test_scan_can_retry_after_failed_input(tmp_path):
    bad = tmp_path / "failed.mov"
    bad.write_bytes(b"invalid")
    folder = tmp_path / "retry"
    with pytest.raises(ValueError):
        inspect(folder, bad)
    assert not folder.exists()
    assert not list(tmp_path.glob(".sakuga-*"))
    source = video(tmp_path / "one.mov", n=1)
    assert inspect(folder, source)["video"]["count"] == 1
    assert set_mask(folder, 1, point=(63, 28))["last"] == 1
    assert "shot" not in read(folder / "scan.json")["source"]


@pytest.mark.parametrize("mode", ["character", "background", "both"])
def test_whole_layer_donor(masked, mode):
    decide(masked, 7, 8, "donor", "Repeated drawing")
    assert (
        main(["draft", str(masked), "--from-review", "--mode", mode, "--strength", "aggressive"])
        == 0
    )
    plan = read(masked / "draft/review.json")
    event = plan["events"][0]
    assert event["boxes"] == [] and event["strength"] == "aggressive"
    assert len(event["features"]) == {"character": 1, "background": 2, "both": 3}[mode]
    mask = load_mask(mask_path(masked, 7), (H, W)) > 0
    for n in (7, 8):
        active = load_mask(masked / f"draft/{n}-matte.png", (H, W)) > 0
        if mode != "background":
            assert active[mask].mean() > 0.95
        else:
            assert not active[mask].any()
        if mode != "character":
            assert active[~mask].mean() > 0.75
        else:
            assert not active[~mask].any()
    audit = export(masked, masked / "master.mov")
    assert audit["unchanged_frames"] == 16 and audit["changed_outside_mattes"] == 0


def test_strength_rescues_moderate_structure_damage():
    rng = np.random.default_rng(137)
    ref = rng.integers(0, 255, (96, 96, 3), dtype=np.uint8)
    damaged = ref.copy()
    damaged[20:76, 20:76] = ref[20:76, 20:76][::-1]
    matte = np.full((96, 96), 255, np.uint8)
    with pytest.raises(ValueError, match="No compatible donor"):
        choose_donor(damaged, {1: ref}, matte=matte)
    patch, alpha, meta = choose_donor(damaged, {1: ref}, matte=matte, strength="aggressive")
    assert 0.56 <= meta["similarity"] < 0.79
    assert alpha.min() == 255 and np.array_equal(patch, ref)
    with pytest.raises(ValueError, match="No compatible donor"):
        choose_donor(damaged, {1: np.zeros_like(ref)}, matte=matte, strength="aggressive")
