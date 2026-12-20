"""Loopback-only review desk. All renders and uploads stay on this machine."""

import io
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
from uuid import uuid4

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image
from starlette.concurrency import run_in_threadpool

from . import media
from .demo import create_demo
from .exposures import inspect
from .masks import click, save_mask
from .repair import Segmenter
from .review import decide
from .storage import digest, inside, save, staging
from .studio import Studio, png

STATIC = Path(__file__).with_name("static")
LOCAL = {"localhost", "127.0.0.1"}


def receive_clip(parent, source, models):
    folder = parent / f"work-{uuid4().hex[:10]}"
    with staging(folder) as root:
        scan = root / "analysis"
        report = inspect(scan, source)
        source.rename(root / source.name)
        (scan / "thumbs").rename(root / "thumbs")
        report["source"] = source.name
        save(report, root / "scan.json")
    return Studio(folder, models)


async def receive(request, dest, limit):
    count = 0
    with dest.open("xb") as f:
        async for chunk in request.stream():
            count += len(chunk)
            if count > limit:
                raise HTTPException(413, "File too large")
            f.write(chunk)


def create_app(folder: Path, models=None, name=None):
    desk = Studio(folder, models, name)
    parent = folder.resolve().parent
    lock = threading.RLock()

    @asynccontextmanager
    async def lifespan(app):
        yield
        desk.reader.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def local(request: Request, call_next):
        host = request.headers.get("host", "").lower()
        origin = request.headers.get("origin")
        if host.split(":")[0] not in LOCAL or (origin and urlparse(origin).netloc.lower() != host):
            return JSONResponse({"detail": "Loopback clients only"}, 403)
        if request.method != "GET" and request.headers.get("x-sakuga-session") != desk.session:
            return JSONResponse({"detail": "Reload this studio session."}, 403)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        return response

    def invalid(request, exc):
        return JSONResponse({"detail": str(exc)[:450]}, 422)

    for cls in (ValueError, OSError, KeyError, TypeError, RuntimeError, TimeoutError):
        app.add_exception_handler(cls, invalid)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/static/{asset}")
    def asset(asset: str):
        if asset not in {"style.css", "desk.js", "icons.svg", "mark.svg"}:
            raise HTTPException(404)
        return FileResponse(STATIC / asset)

    @app.get("/api/state")
    def state():
        with lock:
            return desk.state()

    @app.get("/api/frame/{n}")
    def frame(n: int, after: bool = False, thumb: bool = False, exact: bool = False):
        current = desk
        if not 1 <= n <= current.info["count"]:
            raise HTTPException(404)
        if thumb:
            return FileResponse(inside(current.folder, f"thumbs/{n}.jpg"))
        if after and str(n) in current.plan.get("patches", {}):
            return FileResponse(inside(current.root, f"{n}.png"))
        if exact:
            arr = media.grab(current.source, current.info, [n])[n]
            stream = io.BytesIO()
            Image.fromarray(arr).save(stream, format="PNG", compress_level=1)
            return Response(stream.getvalue(), media_type="image/png")
        return Response(current.reader.get(n), media_type="image/jpeg")

    @app.get("/api/mask/{first}")
    def get_mask(first: int):
        return Response(png(desk.mask(first)), media_type="image/png")

    @app.post("/api/mask/{first}")
    async def put_mask(first: int, request: Request):
        current = desk
        current.run(first)
        limit = current.info["width"] * current.info["height"] * 5 + 8192
        if int(request.headers.get("content-length", limit + 1)) > limit:
            raise HTTPException(413, "Mask too large")
        with Image.open(io.BytesIO(await request.body()), formats=["PNG"]) as im:
            if im.size != (current.info["width"], current.info["height"]):
                raise ValueError("Mask does not match the source size.")
            alpha = np.array(im.getchannel("A") if "A" in im.getbands() else im.convert("L"))
        if not alpha.any() or alpha.min() == 255:
            raise ValueError("Keep some pixels on each side of the mask.")
        save_mask(current.folder, first, alpha)
        return {"first": first, "coverage": float((alpha > 0).mean())}

    @app.post("/api/pick/{first}")
    def pick(first: int, data: dict):
        with lock:
            desk.run(first)
            if desk.models and desk.segmenter is None:
                desk.segmenter = Segmenter(desk.models)
            im = media.grab(desk.source, desk.info, [first])[first]
            mask = click(im, int(data["x"]), int(data["y"]), desk.segmenter)
            return Response(png(mask), media_type="image/png")

    @app.post("/api/decision")
    def decision(data: dict):
        with lock:
            item = decide(
                desk.folder,
                data["first"],
                data["last"],
                data["label"],
                data["reason"],
                route=data.get("route"),
                boxes=data.get("boxes"),
                replace=True,
            )
            return item

    @app.post("/api/pack")
    def prepare(data: dict):
        with lock:
            desk.prepare(data["first"], data["last"], data["mode"])
            return desk.state()

    def page(current, index):
        items = current.sheets()
        if not 0 <= index < len(items):
            raise HTTPException(404)
        return items[index]

    @app.get("/api/sheet/{index}")
    def download(index: int):
        item = page(desk, index)
        filename = item["input"]
        path = inside(desk.exchange, filename)
        if path.suffix.lower() != ".png":
            raise ValueError("PNG sheet required")
        return FileResponse(path, filename=path.name)

    @app.post("/api/sheet/{index}")
    async def upload(index: int, request: Request):
        current = desk
        exchange = current.exchange
        item = page(current, index)
        path = inside(exchange, item["file"])
        if path.suffix.lower() != ".png" or path.exists():
            raise ValueError("Pack a new set before replacing a return.")
        with TemporaryDirectory(dir=exchange) as tmp:
            staged = Path(tmp) / "return.png"
            await receive(request, staged, 160 * 1024 * 1024)
            with Image.open(staged, formats=["PNG"]) as im:
                if im.width * im.height > 80_000_000:
                    raise ValueError("Sheet exceeds 80 megapixels.")
                im.verify()
            if path.exists() or exchange != current.exchange:
                raise ValueError("The sheet changed. Refresh the desk.")
            staged.rename(path)
        return current.sheets()

    @app.post("/api/build")
    def build(data: dict):
        with lock:
            desk.build(data["kind"], data["first"], data["mode"])
            return desk.state()

    @app.post("/api/export")
    def publish(data: dict):
        with lock:
            desk.publish(data.get("only"))
            return desk.state()

    @app.get("/api/master")
    def master():
        current = desk
        if not current.audit or not current.local_master:
            raise HTTPException(404)
        path = inside(current.folder, current.audit["master"])
        if (
            path.suffix.lower() != ".mov"
            or not path.is_file()
            or digest(path) != current.audit["sha256"]
        ):
            raise ValueError("No verified master in this project. Export a new revision.")
        return FileResponse(path, filename=path.name)

    @app.post("/api/import")
    async def load(request: Request, filename: str):
        nonlocal desk
        if (
            Path(filename).name != filename
            or any(c in filename for c in r'\/:*?"<>|')
            or len(filename) > 150
            or Path(filename).suffix.lower() not in {".mp4", ".mkv", ".mov", ".webm", ".avi"}
        ):
            raise ValueError("Select a local video file.")
        with TemporaryDirectory(dir=parent) as tmp:
            path = Path(tmp) / filename
            await receive(request, path, 8 * 1024**3)
            opened = await run_in_threadpool(receive_clip, parent, path, models)
        with lock:
            desk.reader.close()
            desk = opened
        return desk.state()

    return app


def serve(folder=None, port=8765, no_open=False, name=None, models=None):
    import uvicorn

    if not 1 <= port <= 65535:
        raise ValueError("Select a port from 1 to 65535.")
    if folder is None:
        folder = Path.cwd() / ".sakuga-repair" / "harbor"
        if not folder.exists():
            create_demo(folder)
    app = create_app(folder, models, name)
    url = f"http://127.0.0.1:{port}"
    print(f"Review desk: {url}   Project: {folder.name}", flush=True)
    if not no_open:
        threading.Timer(0.8, webbrowser.open, args=(url,)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, log_level="warning")
