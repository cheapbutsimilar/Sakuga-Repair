---
name: sakuga-repair
description: Repair localized defects in animated video with the local Sakuga-Repair CLI or MCP server. Use for cel holds, 2s/3s, smear protection, 2×2 repaint sheets, masks and verified lossless masters. 애니메이션 손상 스캔, 콤마 노출 검토, 스미어 보호, 시트 복원, 무손실 검증.
---

# Sakuga Repair

Use installed `sakuga-repair` or prefix commands with `uv run --locked` in the source tree. Requires FFmpeg and ffprobe. All frames start at 1 and include both ends. Work in a new project folder. Keep originals local.

## First call

- Demo requested or no footage supplied for a smoke test → `sakuga-repair demo work-demo`.
- Footage supplied → `sakuga-repair scan work clip.mov --aggressive`, then `sakuga-repair review work --proposals`. Select one complete `first` to `last` range. Confirm the action, silhouette and contact at normal speed. A scan suggestion alone never authorizes an edit.
- Existing project → reuse it. Read `decisions.json` and the current `review.json` before drafting.
- Existing approved recipe plus source → `sakuga-repair run work clip.mov jobs.json master.mov`. This scans, drafts and verifies a new MOV.

## Repair priorities

1. Inspect flagged exposures and unflagged action beats at 1× and 0.25×. Compare faces, hands, building lines, contact and silhouette with intact drawings on both sides. Check both `structure` and `softness`. Sharp ink can still have broken geometry. Protect intentional smears and occlusions. Treat high motion, cuts and camera moves as review risks.
2. For confirmed collapse, save a foreground matte per drawing and try a whole-layer neighbor transfer first. Omit `--box` by default. Use `--mode character`, `background` (inverse) or `both` as requested. Use `--strength aggressive` for wider alignment tolerance. Reserve explicit boxes for isolated defects with otherwise correct surrounding artwork. Confirm the donor pose and check edges and timing in Split and Diff.
3. If a donor is rejected, copies the defect, breaks continuity or leaves a severe error, change the decision to `redraw` with `--replace`. Pack those full exposures as 2×2 sheets immediately. Group contiguous redraws within a shot and use separate `--name` folders for disjoint ranges. Hand the artist the input PNGs, frame ranges, layer and expected return filenames. Report pending work until reviewed returns are composited. Never substitute mass CV polish for a pending redraw.
4. Use `--cv-polish` only for soft lines with correct anatomy and structure. Count CV-only, donor and redraw frames separately from the actual patches and events in `review.json`. A high changed-frame count alone does not establish repair quality.

## One drawing

Substitute the real project, filenames, frames and source-pixel box for the examples. Pick the matching branch.

| Intent | CLI |
|---|---|
| Protect a readable smear | `sakuga-repair review work 7 8 keep --route smear_preserve --reason "Fast arc between clear poses"` |
| Hold for review | `sakuga-repair review work 7 8 unsure --reason "Possible occlusion"` |
| Restore a masked drawing | `sakuga-repair review work 7 8 donor --reason "Distorted face on repeated drawing"` then `sakuga-repair draft work --from-review --mode character --strength aggressive` |
| Escalate a failed donor | `sakuga-repair review work 7 8 redraw --replace --reason "No intact matching pose"` then `sakuga-repair pack work 7 8 --mode character` |
| Copy a feature | `sakuga-repair review work 7 8 donor --box 60 26 64 56 --reason "Repeated eye"` then `sakuga-repair draft work --from-review` |
| Foreground matte | `sakuga-repair mask work 7 --image matte.png` or `sakuga-repair ui work` |
| Soft lines only | `sakuga-repair draft work --first 7 --last 8 --cv-polish` |
| Repaint externally | `sakuga-repair pack work 7 8 --mode character` |

For repaint, stop until the artist provides the expected PNGs in `work/redraw/`. Preserve grid order. One sheet may return as `return.png`. Use `--mode background` to invert a character mask or `--mode both` for a held character plus individual background frames. White always denotes the character. Supply a matte per drawing or use trusted local SAM 2 Tiny files via `--models models` for repeated exposures. Never request keys, upload files, or start a paid image service.

## Finish

Run `sakuga-repair draft work work/redraw/jobs.json` for sheet jobs. On rejection, report the reason and keep the original. Use a new `--name` across draft, export and verify for a retry. Inspect the candidate PNGs and masks. Export approved exposure starts with `sakuga-repair export work master.mov --only 7`. Recheck with `sakuga-repair verify work master.mov --only 7`.

### Open the review UI before reporting completion

After the last repair finishes, automatically open every completed project in the user's default browser. This applies to CLI, `run` and MCP workflows. Skip the browser only when the user asks or the environment is headless.

1. Launch `sakuga-repair ui work --name final --port 8765` as a persistent local process. Replace `work` and `final` with the actual project folder and verified draft name (often `draft`). Pass the same `--models` directory if used. The CLI opens the browser by default. Omitting the project opens the demo.
2. For a batch, use one tab and a different free loopback port per project. Reuse an existing viewer only if it serves the current result. Leave the viewers running so the user can inspect them after the reply.
3. Check `http://127.0.0.1:PORT/api/state` for the expected source, draft, mode and verified master hash. If a port is busy or stale, use another free port. Share a clickable viewer URL for each clip. If the browser cannot open, give the exact launch command and explain why.

Report actual paths, changed frames, `unchanged_frames/frames`, `changed_outside_mattes`, PTS, audio and any remaining visual review. MP4 and upscale derivatives have no byte-identity claim.

## MCP shortcut

If `sakuga-repair-mcp` is connected, use workspace-relative paths. Call `scan(source="clip.mov", folder="work", aggressive=True)`, then `status(folder="work", first=7, limit=4)`. Use `decide`, `mask`, `pack`, `draft`, `export`, `verify` as above. Pass `strength="aggressive"` to `draft` for wide-tolerance donor repair. The `jobs` path is relative to the server root. A single `demo(folder="work-demo")` exercises the offline path.
