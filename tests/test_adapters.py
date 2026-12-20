import asyncio
import json
import shutil
from types import SimpleNamespace

import numpy as np
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from sakuga_repair import local, media
from sakuga_repair.actions import upscale
from sakuga_repair.cli import main
from sakuga_repair.local import Upscaler, polish
from sakuga_repair.storage import checked, load_rgb, save


def test_polish_preserves_flat_areas():
    rgb = np.full((96, 128, 3), 165, np.uint8)
    rgb[:, 40:50] = np.linspace(40, 165, 10, dtype=np.uint8)[None, :, None]
    corrected = polish(rgb)
    assert np.array_equal(rgb[:, :30], corrected[:, :30])
    assert np.array_equal(rgb[:, 60:], corrected[:, 60:])
    assert np.any(rgb != corrected)
    assert np.abs(corrected.astype(int) - rgb).max() <= 10


@pytest.mark.parametrize("engine", ["auto", "realesrgan", "waifu2x", "lanczos"])
def test_no_models_offline_fallback(monkeypatch, tmp_path, engine):
    monkeypatch.setattr(local.shutil, "which", lambda name: None)
    a, b = tmp_path / "local.png", tmp_path / "up.png"
    Image.new("RGB", (20, 16), (42, 69, 105)).save(a)
    result = upscale(a, b, engine, scale=4)
    assert result["engine"] == "lanczos" and result["fallback"] == (engine != "lanczos")
    assert load_rgb(b).shape == (64, 80, 3)
    with pytest.raises(FileExistsError):
        upscale(a, b, engine)


@pytest.mark.parametrize("engine", ["realesrgan", "waifu2x"])
def test_optional_executable_contract(monkeypatch, tmp_path, engine):
    path = tmp_path / local.ENGINES[engine]
    monkeypatch.setattr(
        local.shutil, "which", lambda name: str(path) if name == path.name else None
    )

    def fake_run(cmd, **opts):
        assert cmd[0] == str(path) and cmd[cmd.index("-s") + 1] == "2"
        assert not opts.get("shell") and opts["cwd"] == tmp_path
        assert cmd[cmd.index("-n") + 1] == (
            "realesr-animevideov3" if engine == "realesrgan" else "0"
        )
        with Image.open(cmd[cmd.index("-i") + 1]) as im:
            im.resize((im.width * 2, im.height * 2)).save(cmd[cmd.index("-o") + 1])
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(local.subprocess, "run", fake_run)
    up = Upscaler()
    assert up.engine == engine
    assert up(np.ones((9, 7, 3), np.uint8)).shape == (18, 14, 3)
    monkeypatch.setattr(
        local.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=2, stderr=b"no gpu")
    )
    with pytest.raises(ValueError, match="no gpu"):
        up(np.ones((9, 7, 3), np.uint8))


def test_video_upscale_preserves_timebase(job):
    source, info, _ = checked(job)
    out = job / "derivative.mov"
    upscale(source, out, "lanczos", 2)
    result = media.index_video(out)
    assert result["width"] == info["width"] * 2 and result["height"] == info["height"] * 2
    assert result["pts"] == info["pts"]


def test_cli_review_and_run(job, capsys):
    assert (
        main(
            [
                "review",
                str(job),
                "7",
                "8",
                "donor",
                "--box",
                "60",
                "26",
                "64",
                "56",
                "--reason",
                "eye",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["label"] == "donor"
    assert main(["review", str(job), "8", "8", "keep", "--reason", "partial"]) == 1
    assert "full exposure" in capsys.readouterr().err
    assert main(["draft", str(job), "--from-review"]) == 0
    assert json.loads(capsys.readouterr().out)["patches"] == [7, 8]
    recipe = job / "recipe.json"
    save({"donors": [{"first": 7, "last": 8, "boxes": [[60, 26, 64, 56]]}]}, recipe)
    run = job.parent / "single-run"
    master = job.parent / "out.mov"
    assert main(["run", str(run), str(job.parent / "shot.mov"), str(recipe), str(master)]) == 0
    assert json.loads(capsys.readouterr().out)["unchanged_frames"] == 16
    assert main(["verify", str(run), str(master)]) == 0
    assert json.loads(capsys.readouterr().out)["changed_outside_mattes"] == 0


def test_stdio_server_from_non_repo_cwd(masked):
    async def exercise():
        program = shutil.which("sakuga-repair-mcp")
        assert program
        params = StdioServerParameters(
            command=program, args=["--root", str(masked.parent)], cwd=masked.parent
        )
        async with (
            stdio_client(params) as (reader, writer),
            ClientSession(reader, writer) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == {
                "scan",
                "status",
                "decide",
                "mask",
                "pack",
                "draft",
                "export",
                "verify",
                "demo",
                "upscale",
            }
            response = await session.call_tool("status", {"folder": "job", "first": 7, "limit": 1})
            assert response.structuredContent["exposures"][0]["first"] == 7
            rejected = await session.call_tool("status", {"folder": "../outside"})
            assert rejected.isError
            for tool, values in [
                ("decide", {"first": 7, "last": 8, "label": "redraw", "reason": "test"}),
                ("draft", {"cv_polish": True, "first": 7, "last": 8}),
                ("export", {"output": "mcp.mov"}),
                ("verify", {"video": "mcp.mov"}),
            ]:
                result = await session.call_tool(tool, {"folder": "job", **values})
                assert not result.isError, result.content
            assert result.structuredContent["unchanged_frames"] == 16

    asyncio.run(asyncio.wait_for(exercise(), timeout=60))
