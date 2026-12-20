# Operator guide

## Set up a project

Run `uv run sakuga-repair scan work shot.mov` in the source directory. With an installed tool, omit `uv run`. Use a new project directory on the same drive as the clip. The source is referenced by a relative path and a SHA-256 digest. Keep its relative location unchanged. If you move or replace it, scan again. Always retain the original.

```text
work/
  scan.json             Video index, cadence, cut barriers, scores and suggestions
  thumbs/               Local preview JPEGs
  decisions.json        Optional, source-bound review log
  masks/7.png           Foreground matte for the drawing starting at frame 7
  redraw/               Input sheets, returned PNGs and jobs.json
  draft/                Review, exact RGB candidates, masks and audit
  master.mov            Example output location
```

The UI runs on loopback. `sakuga-repair ui work` opens a scan. `sakuga-repair ui` opens the bundled demo in `.sakuga-repair/harbor`. The browser's **Open clip** copies the selected file into a fresh `work-…` directory beside the currently opened project, then scans it. The lower status bar names the active project. For large media, scan with the CLI to avoid making a copy. Only one project is active per server. Stop the process with Ctrl+C.

## Review decisions

```sh
sakuga-repair review work --proposals
sakuga-repair review work 7 8 keep --route smear_preserve --reason "Clean swing between key poses"
sakuga-repair review work 7 8 redraw --reason "Missing line at heel" --replace
sakuga-repair review work
```

Use one complete drawing per decision. No entry means unreviewed. `unsure` is an explicit deferral. The CLI requires `--replace` to change an existing decision. The UI updates that same entry. For manual edits, retain the version and source digest. Omit `route` for the default matching route. Remove a stale explicit route if you change the label. A decision file has this shape.

```json
{
  "version": 1,
  "source_sha256": "<copy sha256 from scan.json>",
  "decisions": [
    {"first": 7, "last": 8, "label": "keep", "route": "smear_preserve", "reason": "Readable arc"},
    {"first": 9, "last": 10, "label": "donor", "boxes": [[60,26,64,56]], "reason": "Repeated eye"}
  ]
}
```

| Label | Route | Treatment |
|---|---|---|
| `keep` | `keep_original` or `smear_preserve` | Protect |
| `donor` | `neighbor_copy` | Register the masked layer or a specific feature |
| `redraw` | `ai_repaint` | Prepare an external sheet |
| `occlusion` | `keep_original` | Protect a covered feature |
| `unsure` | `keep_original` | Defer editing |

A split range, overlap, cut crossing or wrong source digest fails validation. The scanner suggests routes. Selecting work explicitly through a recipe overrides those suggestions. Saved human protections have priority. After changing a saved project mask or reviewed donor box, rebuild that drawing before exporting it. An explicit mask in a recipe takes precedence over the project mask. You can still verify an older master against its archived draft.

## Three repair paths

### Neighbor copy

Save a foreground mask and choose **Use donor** to align the entire eligible layer. In a recipe or review decision, omit `boxes` for this behavior. Character registration is held across the exposure. Background registration runs separately per frame. Uncovered borders keep their original pixels. Use `draft work --from-review --mode background --strength aggressive` to relax the donor similarity floor from 0.79 to 0.56 and allow more affine deformation. Check for wrong poses or transferred foreground fragments before approval.

For a localized exception, draw a **Box** on the target feature in the viewer. Use **Use donor** to save the region and build a draft for that exposure. For batch work, record `donor` decisions with boxes, then run `sakuga-repair draft work --from-review`. Rectangles are measured in original pixels, at least 16 × 16. Use multiple boxes for independent features. The rectangle defines the local edit when no separate character matte is present in character mode.

A donor-only recipe can also be supplied directly.

```json
{
  "donors": [
    {"first":7, "last":8, "boxes":[[60,26,64,56]], "radius":6}
  ]
}
```

The radius is 1–60 frames around the exposure. Optional `donor` selects a specific eligible reference. Use `sigma` in (0, 24] for a known blur radius if you want to recover only lost detail. Review the selected frame and similarity in `review.json`. Weak alignment or a feature that moves during the proposed hold is rejected.

### CV polish

```sh
sakuga-repair draft work --first 7 --last 8 --cv-polish --mode character --name polish
```

Supply a foreground mask for predictable control. With no model or matte the CV path tries a stable foreground region on a moving background and rejects ambiguous shots. This pass can emphasize surviving edges. It cannot recover a missing foot. Adding `--cv-polish` to a donor or sheet job processes the replacement before compositing.

### PNG sheets

1. Run `sakuga-repair pack work 7 14 --mode both` or use **2×2 sheets**. Use the exact ends of complete exposures within one shot.
2. The `page-…` set advances by drawing. The `bg-page-…` set advances by source frame. A combined job needs both. Each page starts at the upper left, then upper right, lower left and lower right. Leave unused black cells alone.
3. Edit the input PNGs externally. Preserve tile order, framing, size, palette and contact timing. Avoid captions, grid lines and unrelated global grading. No data is submitted by this tool.
4. Save each PNG beside `jobs.json` using its `file` value, or use **Return** in the sheet dialog. A single page can be called `return.png`. Keep all paths relative to the recipe directory.
5. Run `sakuga-repair draft work work/redraw/jobs.json`. The UI equivalent is **Build draft from returns**. A rejected page includes a reason. Use a fresh `--name` after corrections. `pack --name` changes the recipe directory. `draft --name` changes the candidate directory.

For a portable recipe, copy masks next to the job and add a top-level map such as `"masks": {"7": "subject-7.png", "9": "subject-9.png"}`. The engine also reads per-page maps in legacy recipes. A manual matte takes precedence over automated segmentation. A single unique drawing always needs an explicit mask for a sheet return.

## Masks

```sh
sakuga-repair mask work 7 --image subject.png
sakuga-repair mask work 7 --point 310 180 --replace
sakuga-repair mask work 7 --point 310 180 --models models --replace
```

Save a grayscale PNG at the original display resolution. White selects the subject, black the background and gray a partial blend. Selecting background mode inverts the stored matte. Both mode follows the foreground edge for the held drawing and uses independent background returns. Inspect overlaps and occluders at the edge. Use a foreground matte with both foreground and background coverage.

In the UI, choose **Pick** for connected color or **SAM 2** when models are loaded. Shift-click adds another selection. Brush and erase operate on foreground alpha in source pixels. Undo strokes with Ctrl+Z. **Save mask** stores the selection for the full exposure. On a repeated drawing SAM 2 can also estimate the union of old and new silhouettes from stable seeds during a sheet draft. Check its result in the viewer.

## Delivery

An accepted draft contains `N.png` (RGB replacement), `N-matte.png` (authorized edit coverage) for each changed frame and, when available, a `FIRST-subject.png` per drawing. The manifest records their hashes. No-op pixels remain unchanged.

```sh
sakuga-repair export work work/master.mov --only 7 9
sakuga-repair verify work work/master.mov --only 7 9
sakuga-repair export work work/preview.mp4 --only 7 9
```

Choose first frame numbers only. Use matching `--name` and `--only` values to verify a subset. An export without `--only` applies all accepted jobs when there are no unresolved rejections. Press **Export** in the UI to select exposures and write a new verified MOV. Each UI edit creates a new draft, retaining prior successful repairs for other drawings. Outputs are never overwritten. The badge describes the last verified master for that draft. A master saved outside the project remains at its chosen location.

Exit status is 0 for success, 1 for failed validation or I/O, and 2 for CLI syntax or draft rejections. Read `review.json` before retrying. The primary supported delivery is 8-bit RGB MOV with compatible, copyable audio. If remuxing cannot preserve the source timing or payload, export fails. Preserve high-depth, color-managed and non-picture tracks separately. Upscaling runs as a separate derivative operation and does not preserve pixel identity.
