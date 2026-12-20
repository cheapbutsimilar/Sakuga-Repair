"""Build a versioned source ZIP from an explicit public manifest, with no Git dependency."""

import argparse
import hashlib
import json
import re
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "Sakuga-Repair"
FILES = [
    ".gitattributes",
    ".gitignore",
    ".python-version",
    ".github/workflows/ci.yml",
    "pyproject.toml",
    "uv.lock",
    "README.md",
    "LICENSE",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "DESIGN.md",
    "HANDOFF.md",
    "SECURITY.md",
    "benchmark.py",
    "test_cel.py",
    "pilot/README.md",
    "pilot/A/scan.json",
    "pilot/B/scan.json",
    "docs/ARTWORK.md",
    "docs/TAURI_ROADMAP.md",
    "docs/WORKFLOW.md",
    "scripts/release.py",
    "scripts/compare.py",
    "scripts/capture_ui.py",
    "scripts/install_sam.py",
    "skills/sakuga-repair/SKILL.md",
    *(
        f"src/sakuga_repair/{module}.py"
        for module in (
            "__init__",
            "__main__",
            "actions",
            "cli",
            "demo",
            "engine",
            "exposures",
            "local",
            "masks",
            "mcp_server",
            "media",
            "repair",
            "review",
            "routing",
            "sheets",
            "storage",
            "studio",
            "verify",
            "web",
        )
    ),
    *(
        f"src/sakuga_repair/static/{asset}"
        for asset in ("desk.js", "icons.svg", "index.html", "mark.svg", "style.css")
    ),
    *(
        f"tests/{module}.py"
        for module in (
            "conftest",
            "test_adapters",
            "test_browser",
            "test_decisions",
            "test_engine",
            "test_release",
            "test_studio",
        )
    ),
]
ARTWORK = [
    "src/sakuga_repair/sample/courier.webp",
    "src/sakuga_repair/sample/harbor.webp",
    "docs/assets/before-after-025.gif",
    "docs/assets/before-after-050.gif",
    "docs/assets/comparison.png",
    "docs/assets/mobile.png",
    "docs/assets/studio.png",
]
# Only numeric diagnostics are eligible for publication.
COLUMNS = {
    "frame",
    "seconds",
    "mad",
    "hist",
    "still",
    "island",
    "busy",
    "matches",
    "shift",
    "scale",
}
HOME_PATH = re.compile(
    r"(?i)(?:[a-z]:[/\\]+(?:users|documents and settings)[/\\]+|/(?:users|home)/[^/\s]+/|file:/{2,})"
)
SECRET = re.compile(
    r"(?:gh[pousr]_[A-Za-z0-9_]{25,}|sk-[A-Za-z0-9_-]{30,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY)"
)


def audit(name: str, data: bytes):
    if name not in FILES and name not in ARTWORK:
        raise ValueError(f"Not in public manifest: {name}")
    if name in ARTWORK:
        signature = {".webp": b"RIFF", ".gif": b"GIF8", ".png": b"\x89PNG\r\n\x1a\n"}[
            Path(name).suffix
        ]
        if not data.startswith(signature):
            raise ValueError(f"Invalid illustration {name}")
        if HOME_PATH.search(data.decode("latin-1")):
            raise ValueError(f"Local path in image metadata: {name}")
        return
    text = data.decode("utf-8-sig")
    if HOME_PATH.search(text) or SECRET.search(text):
        raise ValueError(f"Remove local paths or credentials from {name}")
    if name.endswith("scan.json"):
        value = json.loads(text)
        if (
            set(value) != {"rows"}
            or len(value["rows"]) != 720
            or not all(
                set(row) == COLUMNS
                and row["frame"] == i
                and all(type(n) in (float, int) for n in row.values())
                for i, row in enumerate(value["rows"], 1)
            )
        ):
            raise ValueError(f"Non-public fields in {name}")


def build(out: Path, *, root=ROOT) -> Path:
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf8"))["project"][
        "version"
    ]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Invalid release version")
    out.mkdir(exist_ok=True, parents=True)
    destination = out / f"{PREFIX}-v{version}-clean.zip"
    with tempfile.TemporaryDirectory(dir=out) as stage:
        tmp = Path(stage) / "package.zip"
        with ZipFile(tmp, "w", compression=ZIP_DEFLATED) as archive:
            for name in sorted(FILES + ARTWORK):
                path = root / name
                if (
                    not path.is_file()
                    or path.is_symlink()
                    or path.resolve() != root.resolve() / name
                ):
                    raise ValueError(f"Missing or redirected public file: {name}")
                data = path.read_bytes()
                audit(name, data)
                if name in FILES:
                    data = data.replace(b"\r\n", b"\n")
                info = ZipInfo(f"{PREFIX}/{name}", date_time=(2026, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(tmp) as archive:
            if (
                archive.testzip() is not None
                or len(archive.namelist()) != len(set(FILES + ARTWORK))
                or len(set(archive.namelist())) != len(archive.namelist())
            ):
                raise ValueError("Archive integrity check failed")
        tmp.replace(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT)
    artifact = build(parser.parse_args().out)
    print(f"{artifact.name}  {artifact.stat().st_size:,} bytes")
    print(f"SHA-256  {hashlib.sha256(artifact.read_bytes()).hexdigest()}")
