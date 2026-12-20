"""Explicit, optional model installation. No runtime downloads or generation services."""

import argparse
import hashlib
import tempfile
import urllib.request
from pathlib import Path

BASE = (
    "https://huggingface.co/vietanhdev/segment-anything-2-onnx-models/"
    "resolve/071f58077599431edd0e5d2ac52ecca4c78f1cab/"
)
HASHES = {
    "encoder": "4cc015ee18520e93f8c7ddfeaca7436039daaaaf19721b4b96a8810a805e82f7",
    "decoder": "f5a4bd656c143899fb7f52d64ed81e6f6aeb37d477a0b6da50146ac7cf2187bf",
}


def install(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    for part, expected in HASHES.items():
        path = folder / f"sam2_hiera_tiny.{part}.onnx"
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            pending = Path(tmp) / path.name
            if not path.exists():
                print("Downloading", path.name, flush=True)
                with (
                    urllib.request.urlopen(BASE + path.name, timeout=90) as response,
                    pending.open("xb") as sink,
                ):
                    while chunk := response.read(1024 * 1024):
                        sink.write(chunk)
            candidate = pending if pending.exists() else path
            with candidate.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(
                        f"Checksum mismatch for {path.name}. Existing file left untouched."
                    )
            if candidate == pending and not path.exists():
                pending.rename(path)
        print("Verified", path.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path("models"))
    install(parser.parse_args().folder)
