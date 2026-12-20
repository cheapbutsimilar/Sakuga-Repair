from pathlib import Path

import cv2 as cv
import numpy as np
import pytest

from sakuga_repair.engine import draft
from sakuga_repair.exposures import analyze, groups, timeline
from sakuga_repair.local import inbetween, motion
from sakuga_repair.review import decide, decisions, effective
from sakuga_repair.routing import proposals, route
from sakuga_repair.sheets import pack
from sakuga_repair.storage import digest, read, save


@pytest.mark.parametrize(
    ("damage", "fast", "before", "after", "donor", "expected"),
    [
        (False, False, True, True, 4, "keep_original"),
        (True, False, True, True, 4, "neighbor_copy"),
        (True, True, True, True, 4, "smear_preserve"),
        (False, True, True, True, None, "smear_preserve"),
        (True, True, False, True, None, "ai_repaint"),
        (True, True, True, False, None, "ai_repaint"),
        (True, False, True, True, None, "ai_repaint"),
    ],
)
def test_four_routes(damage, fast, before, after, donor, expected):
    assert (
        route(
            damaged=damage, fast_motion=fast, normal_before=before, normal_after=after, donor=donor
        )
        == expected
    )


def test_flow_is_relative_to_camera():
    rng = np.random.default_rng(711)
    frame = rng.integers(0, 256, (108, 192), dtype=np.uint8)
    shifted = np.roll(frame, 5, 1)
    camera = motion(frame, shifted)
    assert camera["pan"] > 4 and camera["flow"] < 2
    moving = frame.copy()
    moving[30:75, 50:140] = shifted[30:75, 50:140]
    assert motion(frame, moving)["flow"] > 3
    a, b = [cv.cvtColor(x, cv.COLOR_GRAY2RGB) for x in (frame, moving)]
    assert np.array_equal(inbetween(a, b, 0), a) and np.array_equal(inbetween(a, b, 1), b)


def test_scan_uses_both_key_poses_and_stops_at_cuts():
    rows = [
        dict(frame=n, still=0, busy=0, mad=0, hist=0, sharpness=100, flow=0, matches=10)
        for n in range(1, 10)
    ]
    rows[4].update(sharpness=8, flow=5)
    rows[5]["flow"] = 7
    r = analyze(rows)
    assert proposals(r, list(timeline(r)))[4]["route"] == "smear_preserve"
    r["barriers"] = [6]
    assert proposals(r, list(timeline(r)))[4]["route"] == "neighbor_copy"
    for row in rows:
        row["matches"] = 0
    assert proposals(r, list(timeline(r)))[4]["route"] == "ai_repaint"


def test_pilot_partial_exposure_cannot_be_selected():
    stats = Path(__file__).parents[1] / "pilot" / "B" / "scan.json"
    report = analyze(read(stats)["rows"])
    assert groups(report, 535, 536) == [[535, 536]]
    for bounds in ((536, 536), (535, 535), (536, 539), (524, 526), (0, 1)):
        with pytest.raises(ValueError):
            groups(report, *bounds)


def test_record_preserves_other_files_and_distinguishes_unreviewed(job):
    scan = job / "scan.json"
    source = job.parent / "shot.mov"
    prior = job / "review.json"
    prior.write_text("unchanged", encoding="utf8")
    hashes = list(map(digest, (source, scan, prior)))
    assert decisions(job)["decisions"] == []
    decide(job, 7, 8, "unsure", "가림 확인")
    assert decisions(job)["decisions"][0]["reason"] == "가림 확인"
    with pytest.raises(ValueError, match="exists"):
        decide(job, 7, 8, "redraw", "reviewed")
    record = decide(job, 7, 8, "keep", "readable smear", route="smear_preserve", replace=True)
    assert record == decide(job, 7, 8, "keep", "readable smear", route="smear_preserve")
    assert (
        next(p for p in effective(job, read(scan)) if p["first"] == 7)["effective"]
        == "smear_preserve"
    )
    assert list(map(digest, (source, scan, prior))) == hashes
    assert not (job / "draft").exists()
    with pytest.raises(ValueError, match="conflicts"):
        draft(job, cv_polish=True, first=7, last=8)


@pytest.mark.parametrize("label", ["keep", "donor", "redraw", "occlusion", "unsure"])
def test_all_labels(job, label):
    item = decide(job, 7, 8, label, "manual")
    assert decisions(job)["decisions"] == [item]


@pytest.mark.parametrize(
    ("a", "b", "label", "why"),
    [
        (8, 8, "redraw", "x"),
        (7, 10, "keep", "x"),
        (7, 8, "invalid", "x"),
        (7, 8, "donor", "  "),
        (7, 8, "keep", None),
    ],
)
def test_invalid_review(job, a, b, label, why):
    with pytest.raises(ValueError):
        decide(job, a, b, label, why)
    assert not (job / "decisions.json").exists()


def test_stale_and_conflicting_json(job):
    decide(job, 7, 8, "redraw", "manual")
    path = job / "decisions.json"
    doc = read(path)
    doc["decisions"] *= 2
    save(doc, path)
    with pytest.raises(ValueError, match="duplicate"):
        decisions(job)
    doc["source_sha256"] = "0" * 64
    save(doc, path)
    with pytest.raises(ValueError, match="hash"):
        decisions(job)
    (job.parent / "shot.mov").write_bytes(b"other")
    with pytest.raises(ValueError, match="changed"):
        pack(job, 7, 8)


def test_sharp_contour_excursion_and_cut_guard(tmp_path):
    from sakuga_repair import media
    from sakuga_repair.cli import main

    good = np.full((108, 192, 3), 200, np.uint8)
    for x in range(20, 180, 16):
        cv.rectangle(good, (x, 20), (x + 9, 89), (35, 35, 35), 2)
    broken = good.copy()
    broken[42:60, 80:110] = np.roll(broken[42:60, 80:110], 7, axis=1)
    source = tmp_path / "line.mov"
    media.encode_rgb(
        source,
        dict(width=192, height=108, pts=list(range(7)), time_base="1/24", rate="24/1", tail=1),
        iter([good] * 3 + [broken] + [good] * 3),
    )
    for aggressive in (False, True):
        folder = tmp_path / str(aggressive)
        assert (
            main(["scan", str(folder), str(source)] + (["--aggressive"] if aggressive else [])) == 0
        )
        report = read(folder / "scan.json")
        assert report["candidates"] == ([4] if aggressive else [])
        hint = report["proposals"][3]
        assert hint["softness"] < 0.16
        if aggressive:
            assert hint["structure"] >= 0.16 and hint["route"] in ("neighbor_copy", "ai_repaint")
    report["barriers"] = [5]
    hints = proposals(
        report,
        list(timeline(report)),
        aggressive=True,
        thumbnail=lambda n: (broken if n == 4 else good)[:, :, 0],
    )
    assert hints[3]["structure"] == 0


def test_single_background_fault_inside_held_exposure():
    gray = np.zeros((135, 240), np.uint8)
    cv.rectangle(gray, (20, 20), (170, 100), 200, 3)
    fault = gray.copy()
    cv.line(fault, (30, 30), (110, 80), 255, 3)
    rows = [dict(sharpness=100, flow=0, matches=10) for _ in range(12)]
    runs = [[n, n + 1] for n in range(1, 13, 2)]
    report = {"rows": rows, "barriers": []}
    hints = proposals(report, runs, aggressive=True, thumbnail=lambda n: fault if n == 6 else gray)
    assert [h["first"] for h in hints if h["candidate"]] == [5]
    rows[4]["flow"] = rows[6]["flow"] = 5
    rows[4]["sharpness"] = rows[5]["sharpness"] = 10
    hints = proposals(report, runs, aggressive=True, thumbnail=lambda n: fault if n == 6 else gray)
    assert hints[2]["route"] == "smear_preserve"
