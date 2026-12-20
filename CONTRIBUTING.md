# Contributing

Use [uv](https://docs.astral.sh/uv/) with Python 3.12 and recent FFmpeg tools on PATH. The suite does not need model weights, original production media, a GPU or a paid service.

```sh
uv sync --locked
uv run playwright install --only-shell chromium
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv build
```

On Linux add `--with-deps` when installing Chromium. For a quick engine-only pass, use `uv run pytest -q -m "not browser"`. The full suite also starts a temporary loopback server and launches the installed MCP command from outside the checkout.

On older Windows Python builds a non-ASCII project location can make an editable installation fail while loading a path file. The default interpreter is pinned to 3.12. To test a regular 3.11 installation in a fresh environment, use these commands.

```sh
uv sync --locked --python 3.11 --no-editable
uv run --python 3.11 --no-sync pytest -q
```

## Regenerate the public media

```sh
uv run sakuga-repair demo work-demo
uv run python scripts/compare.py work-demo work-demo/master.mov --out docs/assets
uv run python scripts/capture_ui.py
uv run python benchmark.py control.json
```

The comparison uses original frames 3–18 at 24 fps. The GIF writer distributes centisecond rounding across the sequence to match 6 and 12 fps. The proof sheet uses frame 7. For another authorized project choose a separate, ignored output folder and specify `--first`, `--last`, and a patched `--frame`. Never direct private renders to the public asset directory. The UI capture script always creates a new isolated example.

## Package checks

Run `uv run python scripts/release.py`. The script reads an explicit manifest, checks numeric fixtures and local-path markers, normalizes text endings and verifies the generated ZIP. The release process requires no Git history. When adding a new public source file, update the manifest and packaging tests together.

Keep experimental projects in ignored `work-*` folders. A pull request should describe the behavior change, show a synthetic reproduction and include tests. If touching cadence or export logic, check the [pilot invariants](pilot/README.md) and decoded RGB outside the authorized matte.
