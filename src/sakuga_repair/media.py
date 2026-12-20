"""File-only PyAV decoding, timestamp-preserving RGB masters and audio checks."""

import json
import math
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

import av
import numpy as np

from .storage import load_rgb

FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mpeg,mpegts,ogg"
READ_OPTIONS = {"protocol_whitelist": "file", "format_whitelist": FORMATS}
DEMUX = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS]


def ff(tool, *args):
    if not shutil.which(tool):
        raise ValueError(f"Install {tool} on PATH, then retry.")
    try:
        result = subprocess.run(
            [tool, "-v", "error", *map(str, args)],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=3600,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{tool} timed out.") from exc
    if result.returncode:
        raise ValueError(f"{tool} failed. " + result.stderr.decode("utf-8", "replace")[-700:])
    return result.stdout.decode("utf-8", "replace")


def probe(path: Path) -> dict:
    if not path.is_file():
        raise ValueError(f"Video not found: {path.name}")
    streams = json.loads(ff("ffprobe", *DEMUX, "-show_streams", "-of", "json", path.resolve()))[
        "streams"
    ]
    video = next(
        (
            s
            for s in streams
            if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if not video:
        raise ValueError("No video stream.")
    w, h = video["width"], video["height"]
    if not 0 < w * h <= 36_000_000:
        raise ValueError("Unsupported video dimensions")
    rotation = next(
        (int(s["rotation"]) for s in video.get("side_data_list", []) if "rotation" in s), 0
    )
    if rotation % 90:
        raise ValueError("Only right-angle display rotation is supported.")
    if rotation % 180:
        w, h = h, w
    rate = next(
        (
            video.get(key)
            for key in ("avg_frame_rate", "r_frame_rate")
            if video.get(key) not in (None, "0/0", "0/1")
        ),
        "24/1",
    )
    tb = Fraction(video["time_base"])
    clock = tb.denominator
    audio = []
    for s in streams:
        if s["codec_type"] != "audio":
            continue
        tick = Fraction(s["time_base"])
        timescale = math.lcm(clock, tick.denominator, int(s.get("sample_rate") or 1))
        if timescale < 2**31:
            clock = timescale
        start = s.get("start_pts")
        audio.append(
            {
                "codec": s["codec_name"],
                "channels": s.get("channels"),
                "sample_rate": s.get("sample_rate"),
                "offset": str(tick * int(start)) if start is not None else None,
            }
        )
    return {
        "width": w,
        "height": h,
        "rate": rate,
        "stream": video["index"],
        "time_base": str(tb),
        "clock": clock,
        "audio": audio,
        "rotation": rotation,
        "sar": video.get("sample_aspect_ratio") or "1:1",
        "end": int(video.get("start_pts") or 0) + int(video.get("duration_ts") or 0),
    }


def decoded(path, info):
    with av.open(str(path.resolve()), options=READ_OPTIONS) as container:
        stream = container.streams[info["stream"]]
        stream.thread_type = "AUTO"
        previous = None
        for frame in container.decode(stream):
            if frame.pts is None or (previous is not None and frame.pts <= previous):
                raise ValueError("Missing or non-monotonic video PTS. Remux first.")
            previous = frame.pts
            yield frame


def index_video(path: Path) -> dict:
    info = probe(path)
    pts = []
    tail = 0
    for frame in decoded(path, info):
        pts.append(frame.pts)
        tail = frame.duration
    if not pts:
        raise ValueError("Empty clip.")
    if info["end"] > pts[-1]:
        tail = info["end"] - pts[-1]
    if not tail:
        tail = (
            pts[-1] - pts[-2]
            if len(pts) > 1
            else round(1 / Fraction(info["time_base"]) / Fraction(info["rate"]))
        )
    info.update(pts=pts, count=len(pts), tail=max(1, tail))
    return info


def rgb(frame, info, size=None):
    turn = info["rotation"] // 90
    dims = (info["width"], info["height"])
    if (frame.width, frame.height) != (dims[::-1] if turn % 2 else dims):
        raise ValueError("Variable resolution clips are unsupported.")
    if size:
        w, h = size[::-1] if turn % 2 else size
        frame = frame.reformat(width=w, height=h, format="rgb24", interpolation="LANCZOS")
    arr = frame.to_ndarray(format="rgb24")
    return np.ascontiguousarray(np.rot90(arr, turn)) if turn else arr


def grab(path, info, numbers, size=None):
    """Seek to a preceding keyframe, fall back to linear decode on broken indexes."""
    if any(type(n) is not int or not 1 <= n <= info["count"] for n in numbers):
        raise ValueError("Frame outside clip")
    todo = {info["pts"][n - 1]: n for n in numbers}
    out = {}
    if not todo:
        return out

    def collect(frames):
        last = max(todo)
        for f in frames:
            if f.pts in todo:
                out[todo.pop(f.pts)] = rgb(f, info, size)
            if not todo or f.pts > last:
                break

    with av.open(str(path.resolve()), options=READ_OPTIONS) as container:
        stream = container.streams[info["stream"]]
        stream.thread_type = "AUTO"
        try:
            container.seek(min(todo), stream=stream, backward=True)
            collect(container.decode(stream))
        except av.error.FFmpegError:
            pass
    if todo:
        collect(decoded(path, info))
    if todo:
        raise ValueError("Some requested frames could not be decoded.")
    return out


def audio_hash(path, tracks, *, pcm):
    if pcm:
        options = ["-c:a", "pcm_f32le"]
    else:
        options = ["-c:a", "copy"]
        for i, track in enumerate(tracks):
            if track["codec"] == "aac":
                options += [f"-bsf:a:{i}", "aac_adtstoasc"]
    return ff(
        "ffmpeg",
        "-nostdin",
        *DEMUX,
        "-i",
        path.resolve(),
        "-map",
        "0:a",
        *options,
        "-f",
        "streamhash",
        "-hash",
        "sha256",
        "-",
    ).strip()


def verify_output(video, ref, source):
    info = index_video(video)
    if (info["width"], info["height"]) != (ref["width"], ref["height"]):
        raise ValueError("Master dimensions changed")
    before, after = Fraction(ref["time_base"]), Fraction(info["time_base"])
    if (
        info["count"] != ref["count"]
        or any(a * before != b * after for a, b in zip(ref["pts"], info["pts"], strict=True))
        or ref["tail"] * before != info["tail"] * after
    ):
        raise ValueError("Frame timestamps or final duration changed")
    if ref["audio"] != info["audio"]:
        raise ValueError("Audio layout or start time changed")
    if ref["audio"]:
        for pcm in (False, True):
            if audio_hash(source, ref["audio"], pcm=pcm) != audio_hash(
                video, ref["audio"], pcm=pcm
            ):
                raise ValueError("Audio payload or decoded samples changed")
    return info


def encode_rgb(path, info, frames, *, preview=False):
    """Encode a sequence of presentation-order RGB arrays. Preserve nonuniform holds."""
    w, h = info["width"], info["height"]
    if preview and (w % 2 or h % 2):
        raise ValueError("MP4 previews require even dimensions. Export MOV instead.")
    tick = Fraction(info["time_base"])
    pts = info["pts"]
    durations = dict(zip(pts, np.diff([*pts, pts[-1] + info["tail"]]).tolist(), strict=True))
    options = {
        "video_track_timescale": str(tick.denominator),
        "movie_timescale": str(tick.denominator),
        "avoid_negative_ts": "disabled",
    }
    with av.open(str(path), mode="w", format="mov", options=options) as movie:
        track = movie.add_stream(
            "libx264" if preview else "libx264rgb", rate=Fraction(info["rate"])
        )
        track.width, track.height = w, h
        track.time_base = track.codec_context.time_base = tick
        track.pix_fmt = "yuv420p" if preview else "rgb24"
        track.codec_context.max_b_frames = 0
        track.options = {"preset": "fast", "crf": "16" if preview else "0", "bf": "0"}
        if not preview:
            track.options = {**track.options, "x264-params": "no-fast-pskip=1"}
        sar = info.get("sar", "1:1")
        if sar not in ("N/A", "0:1"):
            ratio = Fraction(sar.replace(":", "/"))
            track.codec_context.sample_aspect_ratio = (
                1 / ratio if info.get("rotation", 0) % 180 else ratio
            )

        def write(frame):
            for packet in track.encode(frame):
                packet.duration = durations[packet.pts]
                movie.mux(packet)

        for t, arr in zip(pts, frames, strict=True):
            if arr.shape != (h, w, 3) or arr.dtype != np.uint8:
                raise ValueError("Incorrect RGB frame shape or depth.")
            frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
            frame.pts, frame.time_base = t, tick
            write(frame)
        write(None)


def splice(source, info, patches, dest, *, transform=None, scale=1, validate=None):
    """Publish only after the candidate passes timing, audio and requested pixel checks."""
    dest = Path(dest).resolve()
    if dest.exists():
        raise FileExistsError(f"{dest.name} already exists. Choose another output.")
    if dest.suffix.lower() not in (".mov", ".mp4"):
        raise ValueError("Use .mov for lossless RGB or .mp4 for a preview.")
    preview = dest.suffix.lower() == ".mp4"
    target = dict(info, width=info["width"] * scale, height=info["height"] * scale)
    dest.parent.mkdir(parents=True, exist_ok=True)

    def inputs():
        for n, frame in enumerate(decoded(source, info), 1):
            if n > info["count"] or frame.pts != info["pts"][n - 1]:
                raise ValueError("Source no longer matches the scan.")
            a = load_rgb(patches[n]) if n in patches else rgb(frame, info)
            yield transform(a) if transform else a

    with TemporaryDirectory(dir=dest.parent, prefix=".sakuga-") as tmp:
        intermediate = Path(tmp) / "picture.mov"
        pending = Path(tmp) / dest.name
        encode_rgb(intermediate, target, inputs(), preview=preview)
        ff(
            "ffmpeg",
            "-nostdin",
            "-copyts",
            "-i",
            intermediate,
            *DEMUX,
            "-i",
            source.resolve(),
            "-map",
            "0:v:0",
            "-map",
            "1:a?",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-c",
            "copy",
            "-avoid_negative_ts",
            "disabled",
            "-video_track_timescale",
            Fraction(info["time_base"]).denominator,
            "-movie_timescale",
            info["clock"],
            "-movflags",
            "+faststart",
            pending,
        )
        out = verify_output(pending, target, source)
        result = validate(pending, out) if validate is not None else None
        if dest.exists():
            raise FileExistsError("Output already exists")
        pending.rename(dest)
    return result
