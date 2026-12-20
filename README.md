# Sakuga-Repair

**Fix one drawing. Keep the camera moving.**

A local workbench for repairing animation on twos and threes over a moving 24 fps background. Copy a feature from a nearby pose, clean soft ink with OpenCV, or send four drawings to an editor as a single PNG. Every lossless export gets a frame-by-frame RGB check.

![Before and after at quarter speed. A runner sharpens while the harbor keeps moving.](docs/assets/before-after-025.gif)

[Half speed](docs/assets/before-after-050.gif) · [Four-panel proof](docs/assets/comparison.png) · [Workflow](docs/WORKFLOW.md) · [Agent skill](skills/sakuga-repair/SKILL.md) · [Tauri 2 roadmap](docs/TAURI_ROADMAP.md)

*Harbor Run* is a controlled example. The source has eight deliberately blurred frames. Clean artwork supplies the external return. The engine places those four corrected drawings across eight original backgrounds. The other **34 of 42 frames** decode byte-for-byte identically. [How the sample was made](docs/ARTWORK.md)

## Try it locally

Start in the extracted source folder. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and [FFmpeg](https://ffmpeg.org/download.html) with `ffprobe` on PATH. Python 3.12 is the reference environment. No API key, inference service, GPU or downloaded model is required for the example.

```sh
uv sync --locked
uv run sakuga-repair ui
```

Open **http://127.0.0.1:8765** if the browser does not launch automatically. The first launch builds the sample in `.sakuga-repair/harbor`. Choose **Open clip** to scan your own local file. Use **Ctrl+C** in the terminal to stop the server.

For a standalone command on PATH, run `uv tool install .` from the source tree. Both `sakuga-repair` and `sakuga-repair-mcp` are included. The following examples use `uv run` for source checkouts.

![Sakuga-Repair desktop review desk](docs/assets/studio.png)

[Mobile layout](docs/assets/mobile.png) · [CLI and project formats](docs/WORKFLOW.md)

## Why not re-roll?

| Decision | Generating another take | Sakuga-Repair |
|---|---|---|
| One weak eye in a held pose | Select a new take and check the entire action again | Register one nearby feature and inspect its mask |
| Fast, readable smear | A new take may change the contact beat | Protect it with a decision tied to that drawing |
| Background tracking past a held cel | The generator controls the new motion | Reuse each source background or edit every background separately |
| Lost anatomy | The new take can reinterpret the shot | Export a 2×2 repaint sheet. A human chooses the return |
| Delivery proof | Compare the versions visually | Check every timestamp, audio track, changed frame and matte |
| When to choose it | The whole action or framing needs to change | Timing works and the defect is local |

## A five-minute workflow

Frame numbers start at **1**. Both ends of a range are included. Use a fresh folder for each scan. Each command emits JSON so a script or an agent can collect results.

```sh
uv run sakuga-repair demo work-demo
uv run sakuga-repair verify work-demo work-demo/master.mov
uv run sakuga-repair ui work-demo
```

For your own clip, inspect the proposed drawings before selecting any frame numbers.

```sh
uv run sakuga-repair scan work shot.mov
uv run sakuga-repair review work --proposals
uv run sakuga-repair ui work
```

The scanner estimates cuts, holds, residual motion and soft-line outliers. It cannot infer intent or diagnose anatomy. A suggestion never changes a frame. The following branches are independent examples. Substitute a complete drawing and real source coordinates.

Use `scan work shot.mov --aggressive` in a fresh folder to rank local contour deviations between neighboring drawings alongside blur. Inspect `structure` and `softness` in `review --proposals`. A pan, a unique pose or an occlusion can also produce a high score.

### Review the changes

**Patched** lists individual draft frames, including changes inside a hold. White **CV** marks line polish. Orange **DONOR** and **REDRAW** mark donor transfer and returned artwork. Matching ticks above the scrubber locate each edit. **Diff** highlights every changed RGB pixel in orange and shows its count against a dimmed source. The timeline reflects the active draft, even when only a subset was exported.

### Restore a masked layer

```sh
uv run sakuga-repair mask work 7 --image character.png
uv run sakuga-repair review work 7 8 donor --reason "Distorted pose with an intact repeat"
uv run sakuga-repair draft work --from-review --mode character --strength aggressive
```

Omit `--box` to register the full matte, its inverse (`--mode background`) or each layer separately (`--mode both`). Normal strength is the default. Aggressive strength relaxes correlation and affine limits. Inspect alignment before export and send incompatible poses to sheet repair. The `run` command also accepts both flags.

### Borrow a clean feature

```sh
uv run sakuga-repair review work 7 8 donor --box 60 26 64 56 --reason "Repeated eye"
uv run sakuga-repair draft work --from-review
uv run sakuga-repair export work work/master.mov --only 7
```

Boxes use `x y width height` in source pixels. Repeat `--box` for a second feature. An incompatible donor is rejected. Use **Box** and **Use donor** in the UI for visual targeting.

### Repaint with a PNG round trip

```sh
uv run sakuga-repair pack work 7 14 --mode character
```

Edit `work/redraw/page-01-input.png` in a local editor, ComfyUI or a tool of your choice. Preserve the 2×2 grid and tile order. Save the result as `page-01-return.png` beside the input. A single-page job also accepts `return.png`. For each drawing, paint and save a foreground matte in the UI, supply a grayscale PNG with `mask`, or use the optional SAM 2 backend below.

```sh
uv run sakuga-repair draft work work/redraw/jobs.json
uv run sakuga-repair export work work/master.mov
uv run sakuga-repair verify work work/master.mov
```

Once a recipe and returns exist, a new project can reproduce the whole job in one command. Keep any manually supplied masks next to the recipe and list them in its `masks` object.

```sh
uv run sakuga-repair run work-replay shot.mov approved/jobs.json replay.mov
```

| Mode | Subject | Background |
|---|---|---|
| `character` | One repair per drawing | Original pixels outside the matte |
| `background` | Original pixels under the solid foreground matte | One tile per source frame, using the inverted matte |
| `both` | Held drawing pass | Separate full-rate pass, composited behind it |

### Polish or enlarge locally

```sh
uv run sakuga-repair mask work 7 --image character.png
uv run sakuga-repair draft work --first 7 --last 8 --cv-polish --name ink
uv run sakuga-repair export work work/ink.mov --name ink
uv run sakuga-repair upscale work/ink.mov large.mov --engine auto --scale 2
```

`--cv-polish` applies a bounded correction along soft contours. It also works on donor or sheet jobs. The upscaler looks for `realesrgan-ncnn-vulkan`, then `waifu2x-ncnn-vulkan`, then uses Lanczos with unsharp masking. Choose `--engine realesrgan`, `waifu2x` or `lanczos` explicitly. Missing binaries produce a reported fallback. A failed installed binary surfaces an error. An enlarged derivative changes pixel geometry and has no original-resolution identity claim.

### Optional SAM 2

Review the [SAM 2 license](https://github.com/facebookresearch/sam2) and [ONNX conversion](https://huggingface.co/vietanhdev/segment-anything-2-onnx-models) before downloading. The installation script fetches two pinned files and checks SHA-256. Runtime uses local files only.

```sh
uv sync --locked --extra sam
uv run --extra sam python scripts/install_sam.py models
uv run --extra sam sakuga-repair ui work --models models
uv run --extra sam sakuga-repair draft work work/redraw/jobs.json --models models --name segmented
```

Without a model, **Pick** selects connected colors. Brush and erase always edit the character matte. With a model, **SAM 2** uses a point prompt. Repeated drawings can also use automatic old/new silhouette selection at draft time. Unique drawings require an explicit matte for a repaint.

## Review desk

| Keys | Action |
|---|---|
| J / K / L, Space | Reverse, pause, play, or toggle playback |
| ← / → | Step one source frame |
| Shift + ← / → | Jump by exposure |
| 1 / 2 / 3 / 4 | Keep, neighbor copy, protect smear, queue repaint |
| B / E / M, Ctrl + Z | Brush, erase, show mask, undo stroke |
| O / F / ? | Onion skin, fullscreen, shortcut help |

Compare **Before**, **Split** and **After** at 1× or 0.25×. The onion skin uses the previous distinct drawing. The local monitor is silent. Audio is copied and checked during export. Decisions persist in `decisions.json`. Use the dropdown for **occlusion** or **unsure**. Check the returned pixels and contact beats at normal speed before approving an export.

## Agents and MCP

Give an agent [SKILL.md](skills/sakuga-repair/SKILL.md) or copy its directory to your client's skills directory. After `uv tool install .`, configure a local MCP client with a trusted media workspace.

```json
{
  "mcpServers": {
    "sakuga-repair": {
      "command": "sakuga-repair-mcp",
      "args": ["--root", "/absolute/path/to/media-workspace"]
    }
  }
}
```

Replace the example root with a local directory. On Windows use forward slashes. The server uses stdio. Call `demo` with a new folder for a single-call proof, or `scan` → `status` → `decide` → `mask` / `pack` → `draft` → `export` → `verify`. Paths are relative to that root. Repainting pauses for external PNGs. No provider credentials or paid image calls are supported.

## What the verification covers

The MOV master uses lossless H.264 RGB. The verifier decodes source and result as 8-bit RGB, checks every unedited pixel, confirms each patch and matte hash, then checks frame PTS, last-frame duration, audio payloads, decoded samples and start offsets. File bytes of the source container are not the comparison unit. MP4 previews are lossy. Preserve the original for HDR, alpha, subtitles and ancillary track workflows.

A separate 720-frame, 24 fps local pilot reproduced 11 changed frames, 709 unchanged frames and zero changed pixels outside the mattes. Only numerical timing fixtures are public. The included example, test suite and screenshots use independent artwork or synthetic data. Results from a single shot do not establish repair accuracy on other styles.

## Development

```sh
uv sync --locked
uv run playwright install --only-shell chromium
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv build
uv run python scripts/release.py
```

On Linux use `uv run playwright install --with-deps --only-shell chromium`. See [contributing](CONTRIBUTING.md) for reproducing GIFs and screenshots, [design](DESIGN.md) for the algorithms, [release notes](CHANGELOG.md) and the [handoff](HANDOFF.md) for maintainer tasks.

[MIT license](LICENSE) · [Security and media handling](SECURITY.md) · [Tauri 2 plan](docs/TAURI_ROADMAP.md)
