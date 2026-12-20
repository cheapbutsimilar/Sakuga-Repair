"""Capture the public example only. Launches an isolated, temporary loopback project."""

import argparse
import socket
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from playwright.sync_api import expect, sync_playwright

from sakuga_repair.actions import configure
from sakuga_repair.demo import create_demo
from sakuga_repair.web import create_app


def capture(out):
    configure()
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp, socket.socket() as sock, sync_playwright() as pw:
        project = Path(tmp) / "harbor"
        create_demo(project)
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(create_app(project), log_level="error", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            if not server.started:
                raise RuntimeError("Could not start the review desk")
            browser = pw.chromium.launch()
            for width, height, stem in [(1440, 900, "studio"), (390, 844, "mobile")]:
                page = browser.new_page(viewport={"width": width, "height": height})
                errors = []

                def record(msg, errors=errors):
                    if msg.type == "error":
                        errors.append(msg.text)

                page.on("console", record)
                page.on("pageerror", errors.append)
                page.goto(f"http://127.0.0.1:{sock.getsockname()[1]}", wait_until="networkidle")
                expect(page.locator("#image")).to_have_attribute("data-frame", "7")
                expect(page.locator("#audit")).to_contain_text("34 / 42 frames byte-identical")
                expect(page.locator("#saveMask")).to_be_enabled()
                if errors or page.evaluate("document.body.scrollWidth > innerWidth"):
                    raise ValueError(f"Bad layout at {width}px. Errors: {errors}")
                page.screenshot(path=out / f"{stem}.png", full_page=True)
                print(f"{width} x {height}  {stem}.png")
                page.close()
            browser.close()
        finally:
            server.should_exit = True
            thread.join(10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("docs/assets"))
    capture(parser.parse_args().out)
