# Maintainer handoff · 0.1.0

Start with [the workflow](docs/WORKFLOW.md), [design](DESIGN.md) and [contributor checks](CONTRIBUTING.md). Everything needed for the standard suite is in this tree apart from Python dependencies, FFmpeg and Chromium. No other checkout is required.

| Area | Source |
|---|---|
| CLI, output summaries | `src/sakuga_repair/cli.py`, `actions.py` |
| Decode, PTS, audio remux and checks | `media.py`, `verify.py` |
| Cadence, scanner and decisions | `exposures.py`, `routing.py`, `review.py` |
| Local repair, alignment, SAM 2, polish and upscaling | `engine.py`, `repair.py`, `masks.py`, `local.py` |
| Sheet maps and validation | `sheets.py`, `storage.py` |
| Loopback desk | `web.py`, `studio.py`, `static/` |
| MCP | `mcp_server.py`, [agent skill](skills/sakuga-repair/SKILL.md) |
| Reproducible sample | `demo.py`, `sample/`, [artwork notes](docs/ARTWORK.md) |

## Regression contract

The seven original tests remain in [test_cel.py](test_cel.py). Both [numeric fixtures](pilot/README.md) are required. Missing statistics fail the test. The rest of the suite generates footage and masks locally. Chromium exercises real controls over a disposable loopback server.

The published sample spans 42 frames at 24 fps. Frames 1–24 are on twos and 25–42 on threes. The demonstration changes only frames 7–14. Rebuilding with a different codec library can produce a different file hash. Verify the RGB and timing invariants directly.

## Before publishing

1. Run the checks in [CONTRIBUTING.md](CONTRIBUTING.md). Inspect the desktop and mobile captures and the proof sheet.
2. Check the source manifest in `scripts/release.py`. The ZIP has one top-level directory. It excludes working clips, model weights, local environments, agent research and repository metadata.
3. Extract the ZIP into an empty directory, run `uv sync --locked`, then run the test suite and `uv run sakuga-repair demo work-demo`.
4. Review the intended project URL, license and credits before publishing. The release script performs no remote operations.

## Good next investigations

Evaluate missed damage and false positives on unrelated shots. Improve confidence calibration for moving foreground textures and false smears. Add tests for additional containers before extending the export contract. Keep the desktop wrapper decoupled from the pixel engine.
