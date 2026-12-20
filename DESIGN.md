# Design

## The unit of work is a drawing

A drawing can stay fixed for two or three frames while the background moves on every frame. In that case reusing the complete repaired frame freezes the background. Sakuga-Repair stores one foreground correction per exposure and combines it with each appropriate background. All numbers are 1-based, with inclusive ends. Timing comes from the source stream.

## 1. Separate camera motion and holds

PyAV supplies presentation-order RGB frames and timestamps. The scan measures motion on a 48 × 27 grid, compares color histograms and fits a partial affine model to ORB correspondences. Large changes coupled with a histogram jump or poor feature support become cut barriers. The dominant affine model can follow a large subject instead of the set.

Farnebäck flow is computed at a 192-pixel long edge. Median translation estimates camera motion. The 96th percentile of the remaining vector lengths estimates fast local motion. A large translation alone does not prove a smear.

## 2. Group by cadence and suggest routes

The detector scores each transition with `0.55 × busy + 0.006 × mean absolute difference − 0.75 × still`. It looks for three consistent peaks at period two or three and for stable pixels between peaks. When the first transition cannot be measured, a matching first hold may extend a regular train back to frame 1. Unknown regions remain individual frames. Cuts, incomplete exposures, conflicting decisions and partial sheet maps fail validation.

The scanner estimates local softness from the variance of a luminance Laplacian relative to up to four nearby drawings on either side, within the same shot. A 22% drop is a review candidate. Very flat neighborhoods supply insufficient evidence. A clear key pose has a score below 0.17 and some edge energy. Both incoming and outgoing residual motion must reach three normalized pixels for the smear rule.

| Route | Evidence | Effect |
|---|---|---|
| `smear_preserve` | Fast entry and exit between clear key poses | Recommend protection even when soft |
| `keep_original` | No strong anomaly | Keep the original |
| `neighbor_copy` | Soft outlier with nearby textured reference | Request a target box and test actual alignment |
| `ai_repaint` | Soft outlier without a plausible nearby reference | Queue an external PNG handoff |

Proposals are fallible. Camera parallax, intentional defocus and effects can fool them. An explicit job is an artist selection. A saved keep, smear, occlusion or unsure decision blocks repair. A saved donor or redraw decision must agree with the job type. The separate review JSON can be edited by hand. `scan` and `review` never submit generation jobs.

## 3. Reuse nearby art

Start from different drawings in the same shot. Exclude marked defects, occlusions and other active jobs. Match a target rectangle at multiple scales and refine the affine map with ECC. Reject implausible shear, drift, reflections, poor correlation and features that move during a hold. Match the border color and feather the rectangular patch. Known blur can use a detail-only transfer weighted by agreement after re-blurring the donor.

The optional CV polish bounds luminance changes to ten levels per channel and the local neighborhood range. With no model and no manual matte, standalone polish may infer a conservative held region when background movement supplies enough evidence. Review the matte. A flat or unique shot needs an explicit selection.

## 4. Exchange sheets

A character page holds at most four drawings. A background page holds at most four source frames. Pages use row-major 2×2 geometry. A combined recipe lists two independent page sets, allowing a background page boundary inside an exposure only when its neighbors complete the range.

The return reader checks geometry, reduced luminance correlation, global change and the source mapping. Odd-sized returns can be resampled to the original tile dimensions. A layout check can miss swaps of similar poses. Inspect tiles, hands, ground contacts and silhouettes yourself. The external artist or editor is the only source of new linework.

## 5. Composite

White always identifies the subject. An artist matte or a saved UI matte takes precedence. Automatic segmentation of a repeated drawing uses local SAM 2 Tiny ONNX on both the old and returned cels. Stable temporal islands seed candidate masks. The engine scores temporal support, model confidence and old/new overlap, then includes connected stable remnants around the union. Low confidence rejects the drawing.

For normalized foreground alpha `a`, source frame `S[n]`, repaired drawing `C` and repaired background `B[n]`, the resulting RGB is rounded once per blend.

| Mode | Output |
|---|---|
| Character | `a C + (1 − a) S[n]` |
| Background | `a S[n] + (1 − a) B[n]` |
| Both | `a C + (1 − a) B[n]` |

An edit matte records the area eligible for replacement. The full frame can be eligible in combined mode. The original subject matte remains available for inspection. A soft edge authorizes a partial change. A hard zero in an edit matte must never change. All drafts are separate from their sources.

## 6. Prove the result

The encoder takes presentation timestamps from the original and emits a lossless RGB MOV using libx264rgb. FFmpeg remuxes audio by stream copy. Verification compares exact rational presentation timestamps and final frame duration, audio track layout, start offsets, stream payload hashes and decoded float sample hashes. It then decodes both pictures. Every changed frame must equal its candidate PNG, and every changed pixel must lie within the stored edit matte. Only a passing temporary master is published.

The proof covers decoded 8-bit RGB, audio and timing. It cannot assess motion aesthetics, identity, lighting continuity or anatomy. A lossy preview and an enlarged derivative have distinct output contracts. For a numerical control, `uv run python benchmark.py control.json` measures error on deliberately blurred regions of the original sample with held-out truth.
