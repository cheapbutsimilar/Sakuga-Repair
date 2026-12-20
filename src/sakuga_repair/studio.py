"""Local editing session. Browser inputs are frame numbers and actions, never filesystem paths."""

import io
import shutil
import threading
from collections import OrderedDict
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import cv2 as cv
import numpy as np
from PIL import Image

from . import media
from .engine import draft
from .exposures import groups
from .masks import mask_path
from .review import effective
from .sheets import pack
from .storage import checked, child, digest, inside, load_mask, read, save
from .verify import candidates, export


def png(matte):
    image = Image.new("RGBA", (matte.shape[1], matte.shape[0]), "white")
    image.putalpha(Image.fromarray(matte))
    stream = io.BytesIO()
    image.save(stream, format="PNG", compress_level=1)
    return stream.getvalue()


def available(folder, stem, suffix=""):
    for i in range(1, 10000):
        name = (stem if i == 1 else f"{stem}-{i:03d}") + suffix
        if not (folder / name).exists():
            return name
    raise ValueError("Too many revisions. Create a fresh project.")


class FrameReader:
    """Keep sequential playback cheap. Stepping backwards mostly hits the bounded cache."""

    def __init__(self, source, info):
        self.source = source
        self.info = info
        self.cache = OrderedDict()
        self.lock = threading.RLock()
        self.stream = None
        self.position = 0

    def close(self):
        # A clip import can arrive while the browser is prefetching frames.
        with self.lock:
            if self.stream is not None:
                self.stream.close()
                self.stream = None

    def get(self, n):
        with self.lock:
            if n in self.cache:
                self.cache.move_to_end(n)
                return self.cache[n]
            if self.stream is None or n <= self.position or n - self.position > 16:
                self.close()
                self.stream = self._frames(n)
                self.position = n - 1
            while self.position < n:
                try:
                    arr = next(self.stream)
                except StopIteration:
                    self.close()
                    raise ValueError("Cannot decode this frame") from None
                self.position += 1
                ok, data = cv.imencode(
                    ".jpg", cv.cvtColor(arr, cv.COLOR_RGB2BGR), [cv.IMWRITE_JPEG_QUALITY, 96]
                )
                if not ok:
                    raise ValueError("Cannot prepare frame preview")
                self.cache[self.position] = data.tobytes()
                while len(self.cache) > 32:
                    self.cache.popitem(last=False)
            return self.cache[n]

    def _frames(self, n):
        import av

        target = self.info["pts"][n - 1]
        with av.open(str(self.source), options=media.READ_OPTIONS) as container:
            stream = container.streams[self.info["stream"]]
            stream.thread_type = "AUTO"
            try:
                container.seek(target, stream=stream)
                for frame in container.decode(stream):
                    if frame.pts < target:
                        continue
                    if frame.pts != target:
                        break
                    yield media.rgb(frame, self.info)
                    n += 1
                    if n > self.info["count"]:
                        return
                    target = self.info["pts"][n - 1]
            except av.error.FFmpegError:
                pass
        for i, frame in enumerate(media.decoded(self.source, self.info), 1):
            if i >= n:
                yield media.rgb(frame, self.info)


class Studio:
    def __init__(self, folder: Path, models=None, name=None):
        self.folder = folder.resolve()
        self.source, self.info, self.report = checked(self.folder)
        self.source_stamp = (self.source.stat().st_size, self.source.stat().st_mtime_ns)
        self.models = models
        self.segmenter = None
        self.reader = FrameReader(self.source, self.info)
        self.file = inside(self.folder, ".studio.json")
        current = read(self.file) if self.file.is_file() else {}
        self.name = name or current.get("draft", "draft")
        self.redraw = current.get("sheets", "redraw")
        self.session = uuid4().hex
        self.plan = {}
        self.audit = None
        self.local_master = None
        self.refresh()

    @property
    def root(self):
        return child(self.folder, self.name)

    @property
    def exchange(self):
        return child(self.folder, self.redraw)

    def refresh(self):
        review = inside(self.root, "review.json")
        self.plan = read(review) if review.exists() else {}
        self.audit = None
        self.local_master = None
        if self.plan.get("patches"):
            candidates(self.folder, self.name, self.report)
        path = inside(self.root, "verified.json")
        if path.is_file() and self.plan:
            audit = read(path)
            if (
                audit.get("review_sha256") == digest(review)
                and audit.get("source_sha256") == self.report["sha256"]
                and audit.get("changed_outside_mattes") == 0
                and audit.get("verified_pts")
                and audit.get("verified_audio")
            ):
                master = inside(self.folder, audit["master"])
                if master.is_file():
                    if master.suffix.lower() != ".mov" or digest(master) != audit["sha256"]:
                        return
                    self.local_master = (master, master.stat().st_size, master.stat().st_mtime_ns)
                self.audit = audit

    def remember(self):
        save({"draft": self.name, "sheets": self.redraw}, self.file)

    def sheets(self):
        jobs = inside(self.exchange, "jobs.json")
        if not jobs.is_file():
            return []
        recipe = read(jobs)
        if recipe.get("source_sha256") != self.report["sha256"]:
            return []
        items = recipe["sheets"]
        return [
            {
                "input": s["input"],
                "file": s["file"],
                "first": s["first"],
                "last": s["last"],
                "layer": s["layer"],
                "ready": inside(self.exchange, s["file"]).is_file()
                or (len(items) == 1 and inside(self.exchange, "return.png").is_file()),
            }
            for s in items
        ]

    def state(self):
        v = self.info
        tick = Fraction(v["time_base"])
        audit = self.audit
        if (self.source.stat().st_size, self.source.stat().st_mtime_ns) != self.source_stamp:
            raise ValueError("Source changed. Reopen the project.")
        if self.local_master:
            path, size, time = self.local_master
            if not path.is_file() or path.stat().st_size != size or path.stat().st_mtime_ns != time:
                self.audit = audit = self.local_master = None
        if audit and audit["review_sha256"] != digest(inside(self.root, "review.json")):
            self.audit = audit = self.local_master = None
        return {
            "session": self.session,
            "source": self.source.name,
            "sample": self.report.get("sample", False),
            "project": self.folder.name,
            "width": v["width"],
            "height": v["height"],
            "count": v["count"],
            "fps": float(Fraction(v["rate"])),
            "times": [float((t - v["pts"][0]) * tick) for t in v["pts"]],
            "exposures": effective(self.folder, self.report),
            "barriers": self.report["barriers"],
            "candidates": self.report["candidates"],
            "patches": sorted(map(int, self.plan.get("patches", {}))),
            "methods": {
                str(n): event["method"]
                for event in self.plan.get("events", [])
                for n in event["frames"]
                if str(n) in self.plan.get("patches", {})
            },
            "rejected": self.plan.get("rejected", []),
            "draft": self.name,
            "verified": audit,
            "sam": self.models is not None,
            "sheets": self.sheets(),
            "exchange": self.redraw,
            "mode": self.plan.get("mode", "character"),
            "download": bool(self.local_master),
        }

    def run(self, first):
        item = next((e for e in self.report["proposals"] if e["first"] == first), None)
        if not item:
            raise ValueError("Select an exposure start")
        return groups(self.report, first, item["last"])[0]

    def mask(self, first):
        self.run(first)
        shape = (self.info["height"], self.info["width"])
        path = mask_path(self.folder, first)
        if not path.exists():
            path = inside(self.root, f"{first}-subject.png")
        return load_mask(path, shape) if path.exists() else np.zeros(shape, np.uint8)

    def prepare(self, first, last, mode):
        key = available(self.folder, "redraw")
        pack(self.folder, first, last, key, mode)
        self.redraw = key
        self.remember()
        return self.sheets()

    def build(self, kind, first, mode):
        run = self.run(first)
        name = available(self.folder, "draft")
        kwargs = {"models": self.models}
        if kind == "sheet":
            kwargs["jobs"] = inside(self.exchange, "jobs.json")
        elif kind == "polish":
            kwargs.update(first=first, last=run[-1], cv_polish=True, mode=mode)
        elif kind == "donor":
            kwargs.update(from_review=True, mode=mode, donor_first=first)
        else:
            raise ValueError("Unknown repair method")
        plan = draft(self.folder, name=name, **kwargs)
        if plan["rejected"]:
            message = " / ".join(r["reason"] for r in plan["rejected"][:3])
            raise ValueError(f"{name} left for review. {message}")
        # Carry forward unrelated accepted drawings so sequential UI edits are cumulative.
        if self.plan.get("patches"):
            candidates(self.folder, self.name, self.report)
            replaced = {event["frames"][0] for event in plan["events"]}
            new = child(self.folder, name)
            for event in self.plan["events"]:
                a = event["frames"][0]
                if a in replaced:
                    continue
                plan["events"].append(event)
                if "subject_sha256" in event:
                    shutil.copyfile(inside(self.root, f"{a}-subject.png"), new / f"{a}-subject.png")
                for n in event["frames"]:
                    if str(n) in self.plan["patches"]:
                        for key, ext in (("patches", ".png"), ("mattes", "-matte.png")):
                            plan[key][str(n)] = self.plan[key][str(n)]
                            shutil.copyfile(inside(self.root, f"{n}{ext}"), new / f"{n}{ext}")
            save(plan, new / "review.json")
        self.name = name
        self.refresh()
        self.remember()

    def publish(self, only=None):
        dest = self.folder / available(self.folder, "master", ".mov")
        export(self.folder, dest, self.name, only)
        self.refresh()
        return self.audit
