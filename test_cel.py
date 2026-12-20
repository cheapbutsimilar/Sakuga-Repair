from pathlib import Path

import numpy as np
import pytest

from sakuga_repair.engine import donor_candidates, verify_tile
from sakuga_repair.exposures import analyze, groups
from sakuga_repair.repair import apply_alpha, choose_donor, held_support, recover_detail, tile
from sakuga_repair.storage import read


def sequence(period):
    rows = []
    for n in range(1, 25):
        held = (n - 1) % period != 0
        rows.append(
            {
                "frame": n,
                "still": 0.12 if held else 0.02,
                "busy": 0.72 if held else 0.93,
                "mad": 42 if held else 57,
                "hist": 0.08,
                "matches": 80,
            }
        )
    return rows


@pytest.mark.parametrize("period", [2, 3])
def test_cadence_over_fast_background(period):
    r = analyze(sequence(period))
    assert r["barriers"] == []
    assert groups(r, 7, 12) == [list(range(a, a + period)) for a in range(7, 13, period)]


def test_no_hold_in_continuous_motion_or_frozen_shot():
    rows = sequence(1)
    assert not analyze(rows)["cadences"]
    for row in rows:
        row.update(still=1, busy=0, mad=0)
    assert not analyze(rows)["cadences"]


def test_never_cross_a_barrier():
    rows = sequence(2)
    rows[12]["hist"] = 0.8
    report = analyze(rows)
    assert 13 in report["barriers"]
    with pytest.raises(ValueError):
        groups(report, 11, 14)
    assert max(donor_candidates(report, [11, 12], 8)) < 13


def test_grid_boundaries_and_wrong_frames():
    grid = np.zeros((101, 160, 3), np.uint8)
    grid[50:, 80:] = 200
    assert tile(grid, 3, (50, 80, 3)).min() == 200
    with pytest.raises(ValueError):
        tile(grid, 2, (50, 50, 3))
    with pytest.raises(ValueError):
        verify_tile(grid, np.flip(grid, axis=0))
    with pytest.raises(ValueError):
        held_support([grid, grid])


def test_donor_and_mask_locality():
    rng = np.random.default_rng(24)
    src = rng.integers(0, 256, (160, 280, 3), dtype="uint8")
    ref = np.roll(src, 6, axis=1)
    box = [95, 48, 80, 65]
    patch, mask, q = choose_donor(src, {20: np.zeros_like(src), 21: ref}, box)
    assert q["donor"] == 21 and q["similarity"] > 0.97
    assert np.array_equal(apply_alpha(src, patch, mask)[mask == 0], src[mask == 0])
    with pytest.raises(ValueError):
        choose_donor(src, {20: np.zeros_like(src)}, box)
    detail, alpha = recover_detail(src, patch, mask, 3)
    assert np.all(alpha <= mask) and detail.shape == src.shape


def test_pilot_regression():
    root = Path(__file__).parent / "pilot"
    a, b = [analyze(read(root / k / "scan.json")["rows"]) for k in "AB"]
    assert len(groups(a, 421, 462)) == 21
    assert groups(b, 144, 146) == [[144, 145, 146]]
    assert groups(b, 535, 542) == [[535, 536], [537, 538], [539, 540], [541, 542]]
    assert not set(range(596, 618)) & set(b["barriers"])
    assert 525 in b["barriers"]
