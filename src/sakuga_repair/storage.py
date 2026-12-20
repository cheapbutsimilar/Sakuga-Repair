"""Small, portable project files. Never deserialize Python objects from a project."""

import json
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import numpy as np
from PIL import Image


def read(file: Path) -> dict:
    data = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {file.name}")
    return data


def digest(file: Path) -> str:
    with file.open("rb") as stream:
        result = sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def save(data: dict, path: Path):
    """Commit a complete UTF-8 document even on interruption or a full disk."""
    content = json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as tmp:
        pending = Path(tmp.name)
        try:
            tmp.write(content.encode())
        except BaseException:
            tmp.close()
            pending.unlink(missing_ok=True)
            raise
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def inside(folder: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("Expected a relative project path")
    root = folder.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or root == path:
        raise ValueError("Path escapes the project")
    return path


def child(folder: Path, name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
        raise ValueError("Use letters, digits, - or _ for a project subfolder")
    return inside(folder, name)


@contextmanager
def staging(folder: Path):
    """A failed scan, pack or draft must never leave a half-valid project."""
    if folder.exists():
        raise FileExistsError(f"{folder.name} already exists. Choose a new name.")
    folder.parent.mkdir(exist_ok=True, parents=True)
    temp = Path(tempfile.mkdtemp(dir=folder.parent, prefix=".sakuga-"))
    try:
        yield temp
        if folder.exists():
            raise FileExistsError(f"{folder.name} already exists.")
        temp.rename(folder)
    finally:
        if temp.is_dir():
            shutil.rmtree(temp)


def relative_source(folder: Path, source: Path):
    try:
        return Path(os.path.relpath(source.resolve(), folder.resolve())).as_posix()
    except ValueError as exc:
        raise ValueError("Keep the project and source on the same drive") from exc


def checked(folder: Path, *, boundary: Path | None = None):
    report = read(inside(folder, "scan.json"))
    if report.get("version") != 1:
        raise ValueError("Expected a v1 project. Scan the source first.")
    source = (folder / report["source"]).resolve()
    if boundary and not source.is_relative_to(boundary.resolve()):
        raise ValueError("Source outside workspace")
    if not source.is_file() or digest(source) != report["sha256"]:
        raise ValueError("Source missing or changed since scan")
    return source, report["video"], report


def load_rgb(path: Path):
    with Image.open(path, formats=["PNG"]) as im:
        return np.asarray(im.convert("RGB"))


def load_mask(path: Path, shape):
    with Image.open(path, formats=["PNG"]) as im:
        if im.size != (shape[1], shape[0]):
            raise ValueError("Mask size differs from source")
        return np.array(im.convert("L"))
