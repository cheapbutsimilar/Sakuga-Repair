import asyncio
import io

import httpx
import numpy as np
import pytest
from PIL import Image

from sakuga_repair.engine import draft
from sakuga_repair.exposures import groups
from sakuga_repair.storage import checked, digest, load_rgb
from sakuga_repair.studio import Studio
from sakuga_repair.verify import export
from sakuga_repair.web import create_app


def test_api_scope_and_local_session(masked):
    async def exercise():
        transport = httpx.ASGITransport(app=create_app(masked))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8765"
        ) as client:
            assert (
                await client.get("/api/state", headers={"host": "other.invalid"})
            ).status_code == 403
            state = (await client.get("/api/state")).json()
            header = {"x-sakuga-session": state["session"]}
            assert (await client.post("/api/decision", json={})).status_code == 403
            foreign = header | {"origin": "https://untrusted.invalid"}
            assert (await client.post("/api/decision", headers=foreign, json={})).status_code == 403
            assert (await client.get("/api/frame/0")).status_code == 404
            assert (await client.get("/api/sheet/-1")).status_code == 404
            assert (await client.get("/api/master")).status_code == 404
            assert (
                await client.post("/api/import?filename=../bad.mov", headers=header, content=b"x")
            ).status_code == 422
            assert (
                await client.post("/api/mask/7", headers=header, content=b"x")
            ).status_code == 422
            assert (
                await client.post(
                    "/api/pack", headers=header, json={"first": 8, "last": 8, "mode": "both"}
                )
            ).status_code == 422
            r = await client.post("/api/pick/7", headers=header, json={"x": 63, "y": 28})
            with Image.open(io.BytesIO(r.content)) as im:
                assert im.mode == "RGBA" and im.getpixel((63, 28))[3] == 255
            r = await client.get("/api/frame/7?exact=true")
            assert r.headers["content-type"] == "image/png"
            assert "frame-ancestors 'none'" in r.headers["content-security-policy"]

    asyncio.run(exercise())


def test_cumulative_revisions_and_stale_verification(masked):
    studio = Studio(masked)
    assert studio.state()["verified"] is None
    studio.build("polish", 7, "character")
    original = digest(studio.root / "7.png")
    studio.build("polish", 9, "background")
    assert digest(studio.root / "7.png") == original
    assert set(studio.state()["patches"]) == {7, 8, 9, 10}
    result = studio.publish([7])
    assert result["unchanged_frames"] == 16 and studio.state()["download"]
    reopened = Studio(masked)
    assert reopened.name == studio.name
    assert reopened.state()["verified"] == result
    (masked / result["master"]).write_bytes(b"changed")
    assert reopened.state()["verified"] is None
    assert Studio(masked).state()["verified"] is None


def test_automatic_cv_only_uses_supported_pixels(job):
    report = checked(job)[2]
    assert groups(report, 7, 8) == [[7, 8]]
    plan = draft(job, first=7, last=8, cv_polish=True)
    assert plan["events"][0]["mask_source"] == "held_support"
    before = load_rgb(job / "draft/7.png")
    after = load_rgb(job / "draft/8.png")
    assert np.array_equal(before[30:77, 60:130], after[30:77, 60:130])
    assert not np.array_equal(before[:10], after[:10])


def test_empty_subset_is_not_implicit_approval(masked):
    draft(masked, first=7, last=8, cv_polish=True)
    with pytest.raises(ValueError, match="at least one"):
        export(masked, masked / "nothing.mov", only=[])
