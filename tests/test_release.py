import json
import re
import runpy
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image

from sakuga_repair import __version__
from sakuga_repair.demo import create_demo
from sakuga_repair.storage import digest, read

ROOT = Path(__file__).resolve().parents[1]
release = runpy.run_path(str(ROOT / "scripts/release.py"))
compare = runpy.run_path(str(ROOT / "scripts/compare.py"))


def test_curated_archive_is_repeatable_and_self_contained(tmp_path):
    first = release["build"](tmp_path)
    assert first.name == f"Sakuga-Repair-v{__version__}-clean.zip"
    before = digest(first)
    assert digest(release["build"](tmp_path)) == before
    with ZipFile(first) as archive:
        assert archive.testzip() is None
        paths = set()
        for item in archive.infolist():
            parts = Path(item.filename).parts
            assert parts[0] == "Sakuga-Repair" and ".." not in parts
            assert not set(parts) & {".git", ".venv", "__pycache__", "private", "models", "reviews"}
            assert Path(item.filename).suffix not in {
                ".mp4",
                ".mov",
                ".onnx",
                ".pyc",
                ".env",
                ".zip",
            }
            paths.add(item.filename.partition("/")[2])
        assert {
            ".github/workflows/ci.yml",
            "pyproject.toml",
            "uv.lock",
            "skills/sakuga-repair/SKILL.md",
            "README.md",
            "src/sakuga_repair/mcp_server.py",
            "src/sakuga_repair/static/desk.js",
        } <= paths
        for directory in ("src", "tests", "scripts", "skills", "docs"):
            files = {
                f.relative_to(ROOT).as_posix()
                for f in (ROOT / directory).rglob("*")
                if f.is_file()
                and "__pycache__" not in f.parts
                and f.suffix
                in {".py", ".md", ".css", ".html", ".svg", ".js", ".webp", ".gif", ".png"}
            }
            assert files <= paths
        for name in paths:
            if not name.endswith(".md"):
                continue
            text = (ROOT / name).read_text(encoding="utf8")
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if "://" in link or link.startswith("#"):
                    continue
                target = ((ROOT / name).parent / link.split("#")[0]).resolve().relative_to(ROOT)
                assert target.as_posix() in paths


def test_path_and_fixture_guards():
    audit = release["audit"]
    with pytest.raises(ValueError, match="manifest"):
        audit("work/secret.mov", b"video")
    fake = "/".join(["D:", "Users", "someone", "clip.mov"])
    with pytest.raises(ValueError, match="paths"):
        audit("README.md", fake.encode())
    with pytest.raises(ValueError, match="Non-public"):
        audit("pilot/A/scan.json", json.dumps({"source": "fake", "rows": []}).encode())


def test_public_example_and_comparison_timing(tmp_path):
    job = tmp_path / "demo"
    result = create_demo(job)
    report = read(job / "scan.json")
    assert result["unchanged_frames"] == 34 and result["frames"] == 42
    assert set(map(int, result["changed_pixels"])) == set(range(7, 15))
    assert [(r["period"], r["drawings"]) for r in report["cadences"]] == [(2, 12), (3, 6)]
    assert {7, 9, 11, 13} <= set(report["candidates"])
    compare["render"](job, job / "master.mov", tmp_path, first=5, last=16, frame=7, width=240)
    for tag, duration in [("025", 2000), ("050", 1000)]:
        with Image.open(tmp_path / f"before-after-{tag}.gif") as gif:
            assert gif.n_frames == 12
            delays = []
            for i in range(gif.n_frames):
                gif.seek(i)
                delays.append(gif.info["duration"])
            assert sum(delays) == duration and max(delays) - min(delays) <= 10
    with Image.open(tmp_path / "comparison.png") as im:
        assert im.width == 722 and im.height > 400


def test_public_artifacts_match_documentation():
    for tag, duration in [("025", 2670), ("050", 1330)]:
        with Image.open(ROOT / "docs/assets" / f"before-after-{tag}.gif") as gif:
            assert gif.n_frames == 16
            total = 0
            for n in range(gif.n_frames):
                gif.seek(n)
                total += gif.info["duration"]
            assert total == duration
    with Image.open(ROOT / "docs/assets/studio.png") as im:
        assert im.size == (1440, 900)
    with Image.open(ROOT / "docs/assets/mobile.png") as im:
        assert im.width == 390 and im.height >= 844
