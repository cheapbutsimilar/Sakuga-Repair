"""Run against a real loopback server using Playwright's Chromium headless shell."""

import re
import socket
import threading
import time

import numpy as np
import pytest
import uvicorn
from PIL import Image
from playwright.sync_api import expect, sync_playwright

from sakuga_repair.engine import draft
from sakuga_repair.storage import load_rgb, read
from sakuga_repair.verify import export
from sakuga_repair.web import create_app

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        app = pw.chromium.launch()
        yield app
        app.close()


@pytest.fixture
def live(masked):
    draft(masked, cv_polish=True, first=7, last=8)
    export(masked, masked / "master.mov")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(create_app(masked), log_level="error", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 12
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(8)


@pytest.fixture
def page(browser, live):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.set_default_timeout(8000)
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
    page.goto(live)
    expect(page.locator("#image")).to_have_attribute("data-frame", "7")
    expect(page.locator("#saveMask")).to_be_enabled()
    yield page
    page.close()
    assert not errors


def test_viewports_transport_and_review(page, masked):
    expect(page.locator("#audit")).to_contain_text("16 / 18 frames byte-identical")
    page.click("#audit")
    expect(page.locator("#dialog")).to_contain_text("0 px")
    page.keyboard.press("Escape")
    for width, height in [(1440, 900), (390, 844), (320, 700), (1024, 768), (1440, 900)]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function("""() => Math.abs(document.querySelector('#picture').clientWidth/
            document.querySelector('#picture').clientHeight-16/9)<0.03""")
        assert page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
        assert page.evaluate("""() => ['.viewbar','.transport','.maskActions','.tools','.reviewRow',
             '.timelineHead','aside','.top'].every(s=>{const el=document.querySelector(s);
                return el.scrollWidth<=el.clientWidth+1})""")
        if width >= 1024:
            assert page.evaluate(
                "document.querySelector('aside').scrollHeight<=document.querySelector('aside').clientHeight+2"
            )
    page.keyboard.press("ArrowRight")
    expect(page.locator("#image")).to_have_attribute("data-frame", "8")
    expect(page.locator("#range")).to_have_text("F007 – 008")
    page.keyboard.press("ArrowLeft")
    page.click('[data-speed="0.25"]')
    page.keyboard.press("l")
    page.wait_for_function("() => document.querySelector('#playhead').valueAsNumber>8")
    page.keyboard.press("k")
    now = int(page.locator("#playhead").input_value())
    page.keyboard.press("j")
    page.wait_for_function("n=>document.querySelector('#playhead').valueAsNumber<n", arg=now)
    page.keyboard.press("k")
    page.click('[data-first="7"]')
    page.click('[data-speed="1"]')
    page.click("#onion")
    expect(page.locator("#onion")).to_have_attribute("aria-pressed", "true")
    bounds = page.locator("#wipe").bounding_box()
    page.mouse.move(bounds["x"] + 20, bounds["y"] + 55)
    page.mouse.down()
    page.mouse.move(bounds["x"] + 150, bounds["y"] + 55)
    page.mouse.up()
    assert int(page.locator("#wipe").get_attribute("aria-valuenow")) > 55
    for i, key in enumerate(("keep_original", "neighbor_copy", "smear_preserve", "ai_repaint"), 1):
        with page.expect_response("**/api/decision") as saved:
            page.keyboard.press(str(i))
        assert saved.value.ok
        expect(page.locator(f'[data-route="{key}"]')).to_have_attribute("aria-pressed", "true")
        assert read(masked / "decisions.json")["decisions"][0]["route"] == key
    page.select_option("#verdict", "unsure")
    expect(page.locator("#suggestion")).to_contain_text("unsure")
    page.fill("#reason", "Needs a closer look")
    page.click("#note")
    page.wait_for_function(
        "() => document.querySelector('#suggestion').title==='Needs a closer look'"
    )
    page.reload()
    expect(page.locator("#reason")).to_have_value("Needs a closer look")
    page.click('[data-filter="reviewed"]')
    expect(page.locator(".card")).to_have_count(1)


def test_monitor_signal_and_fullscreen_controls(page):
    frame_display = page.locator("#matrix")
    scope = page.locator("#scopeSource")
    waveform = page.locator("#waveform")
    expect(frame_display).to_have_attribute("aria-label", "Frame 7 of 18")
    expect(scope).to_have_text("B / Luma")
    initial = waveform.evaluate("el => el.toDataURL()")
    page.click('[data-view="before"]')
    expect(scope).to_have_text("A / Luma")
    page.click('[data-view="after"]')
    expect(scope).to_have_text("B / Luma")
    page.keyboard.press("ArrowRight")
    expect(page.locator("#image")).to_have_attribute("data-frame", "8")
    expect(frame_display).to_have_attribute("aria-label", "Frame 8 of 18")
    assert waveform.evaluate("el => el.toDataURL()") != initial
    page.keyboard.press("f")
    expect(page.locator("#monitor #viewbar")).to_be_visible()
    page.click('[data-view="split"]')
    expect(page.locator("#wipe")).to_be_visible()
    page.click("#fit")
    expect(page.locator("#fit span")).to_have_text("2×")
    page.click("#full")
    expect(page.locator("#top #viewbar")).to_be_visible()
    expect(page.locator("#image")).to_have_attribute("data-frame", "8")
    page.set_viewport_size({"width": 2560, "height": 1440})
    expect(page.locator("#waveformA")).to_be_visible()
    expect(waveform).to_be_visible()
    assert page.locator(".counter").bounding_box()["y"] < 60
    # Chromium requires a normal window before changing viewport dimensions.
    for width, height in ((390, 844), (844, 390)):
        page.set_viewport_size({"width": width, "height": height})
        page.click("#full")
        expect(page.locator("#monitor #viewbar")).to_be_visible()
        page.wait_for_function("""() => {
            const bar = document.getElementById('viewbar').getBoundingClientRect();
            const image = document.getElementById('picture').getBoundingClientRect();
            return bar.top === 0 && bar.bottom <= image.top && image.height >= 210 &&
                image.bottom <= document.querySelector('.transport').getBoundingClientRect().top;
        }""")
        page.click("#full")
        expect(page.locator("#top #viewbar")).to_be_visible()


def test_compact_inspector_and_filmstrip(page):
    picture = page.locator("#picture")
    size = picture.bounding_box()
    assert size["width"] >= 1100 and size["height"] >= 620
    assert page.locator("aside").bounding_box()["width"] <= 290
    assert page.evaluate("""() => Array.from(document.querySelectorAll(
        'button, input, select, .block, dialog, .frames'
    )).every(el => parseFloat(getComputedStyle(el).borderRadius) <= 1)""")
    for width, height in (
        (1060, 820),
        (1440, 700),
        (1280, 720),
        (640, 960),
        (320, 700),
        (390, 844),
    ):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function("""() => {
            const box = document.querySelector('[aria-current="true"]').getBoundingClientRect();
            const rack = document.querySelector('aside');
            return box.left >= -1 && box.right <= innerWidth + 1 &&
                rack.scrollHeight <= rack.clientHeight + 1 &&
                document.documentElement.scrollWidth <= innerWidth;
        }""")
        expect(page.locator("#waveform")).to_be_visible()
    page.screenshot(full_page=True)
    expect(page.locator('[aria-current="true"]')).to_be_in_viewport(ratio=0.98)
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    expect(picture).to_be_in_viewport(ratio=0.98)
    expect(page.locator("#saveMask")).to_be_in_viewport()


def test_mobile_brush_selection_and_export(page, masked):
    page.set_viewport_size({"width": 390, "height": 844})
    page.click('[data-mode="background"]')
    expect(page.locator("#visible")).to_have_attribute("aria-pressed", "true")
    page.click('[data-mode="character"]')
    page.click('[data-tool="pick"]')
    page.locator("#overlay").click(position={"x": 130, "y": 59})
    expect(page.locator("#saveMask")).to_have_text("Save mask *")
    page.click('[data-tool="brush"]')
    page.locator("#overlay").click(position={"x": 44, "y": 55})
    page.click('[data-tool="erase"]')
    page.locator("#overlay").click(position={"x": 44, "y": 55})
    page.click("#undo")
    page.click("#saveMask")
    expect(page.locator("#status")).to_contain_text("Mask saved")
    with Image.open(masked / "masks/7.png") as im:
        assert im.getpixel((22, 27)) > 0 and im.getpixel((64, 28)) > 0
        assert im.getpixel((180, 100)) == 0
    page.click("#polish")
    expect(page.locator("#status")).to_contain_text("Review before export")
    expect(page.locator("#audit")).to_contain_text("Not yet verified")
    page.click("#export")
    page.click("#publish")
    expect(page.locator("#audit")).to_contain_text("16 / 18 frames byte-identical")
    assert (masked / "master-002.mov").is_file()
    with page.expect_download() as info:
        page.locator("#dialogBody a").click()
    assert info.value.suggested_filename == "master-002.mov"


def test_file_exchange_and_import(page, masked):
    page.click('[data-mode="both"]')
    page.click("#sheets")
    page.click("#pack")
    expect(page.locator(".sheet")).to_have_count(2)
    for i, stem in enumerate(["page-01", "bg-page-01"]):
        board = load_rgb(masked / "redraw" / f"{stem}-input.png").copy()
        board[:, :, i] = np.minimum(board[:, :, i], 240) + 12
        edited = masked / f"artist-{i}.png"
        Image.fromarray(board).save(edited)
        with page.expect_file_chooser() as chooser:
            page.locator(f'[data-upload="{i}"]').click()
        chooser.value.set_files(edited)
        expect(page.locator(f'[data-upload="{i}"]')).to_have_text("Ready")
    page.click("#applySheets")
    expect(page.locator("#status")).to_contain_text("Review before export")
    expect(page.locator('[data-first="7"] .badge')).to_have_text("REDRAW")
    plan = read(masked / "draft-002/review.json")
    assert plan["mode"] == "both" and len(plan["events"][0]["tiles"]) == 3
    page.set_input_files("#file", masked.parent / "shot.mov")
    expect(page.locator("#project")).to_have_text(re.compile("^work-"))
    expect(page.locator("#audit")).to_contain_text("Not yet verified")


def test_patched_ticks_and_exact_diff(page, masked):
    page.click('[data-filter="patched"]')
    expect(page.locator(".card")).to_have_count(2)
    expect(page.locator(".card .badge.cv")).to_have_text(["CV", "CV"])
    tick = """n => {
        const c = document.querySelector('#ruler');
        const x = Math.round((n-1)*(c.width-1)/17);
        return [...c.getContext('2d').getImageData(x,0,1,1).data];
    }"""
    assert page.evaluate(tick, 7) == [238, 238, 233, 255]
    assert page.evaluate(tick, 6)[3] == 0
    page.click('[data-first="8"]')
    page.click("#onion")
    page.click("#visible")
    page.click('[data-view="diff"]')
    expect(page.locator("#onion")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#visible")).to_have_attribute("aria-pressed", "false")
    expect(page.locator("#wipe")).to_be_hidden()
    expect(page.locator("#image")).to_have_attribute("data-frame", "8")
    expect(page.locator('[data-first="8"]')).to_have_attribute("aria-current", "true")
    from sakuga_repair import media
    from sakuga_repair.storage import checked

    original = media.grab(*checked(masked)[:2], [8])[8]
    changed = np.any(original != load_rgb(masked / "draft/8.png"), axis=2)
    expect(page.locator("#postLabel")).to_have_text(f"Δ {changed.sum():,} px")
    pixels = page.locator("#image").evaluate("""c => {
        const p = c.getContext("2d").getImageData(0,0,c.width,c.height).data;
        const indices = [];
        for(let i=0;i<p.length;i+=4)
          if(p[i]===240 && p[i+1]===90 && p[i+2]===36) indices.push(i/4);
        return indices;
    }""")
    assert pixels == np.flatnonzero(changed).tolist()
    page.keyboard.press("ArrowRight")
    expect(page.locator("#postLabel")).to_have_text("Δ 0 px")
    page.click('[data-first="7"]')
    page.click("#donor")
    expect(page.locator(".card .badge")).to_have_text(["DONOR", "DONOR"])
    assert page.evaluate(tick, 7) == [240, 90, 36, 255]
    expect(page.locator("#postLabel")).to_contain_text("After")
