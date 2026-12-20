"""Make two frame-faithful GIFs and a four-panel proof from an audited 24 fps MOV."""

import argparse
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from sakuga_repair import media
from sakuga_repair.storage import checked, child, digest, load_mask, read

INK = "#0F0E12"
ACCENT = "#F05A24"


def delays(count, speed):
    """Distribute rounding across GIF's 10 ms ticks rather than drifting each frame."""
    times = [round(i * 100 / (24 * Fraction(speed))) for i in range(count + 1)]
    return [(b - a) * 10 for a, b in zip(times[:-1], times[1:], strict=True)]


def panel(image, title, stamp, width):
    w, h = image.size
    height = round(width * h / w)
    head = max(30, round(width * 0.069))
    surface = Image.new("RGB", (width, head + height), INK)
    surface.paste(image.convert("RGB").resize((width, height), Image.Resampling.LANCZOS), (0, head))
    draw = ImageDraw.Draw(surface)
    font = ImageFont.load_default(size=round(head * 0.42))
    draw.rectangle((12, head // 2 - 5, 15, head // 2 + 5), fill=ACCENT)
    draw.text((24, head // 2), title, fill="#F0F0F0", font=font, anchor="lm")
    draw.text((width - 13, head // 2), stamp, fill="#C4C4C4", font=font, anchor="rm")
    return surface


def layout(*images):
    w, h = images[0].size
    result = Image.new("RGB", (2 * w + 2, (h + 2) * (len(images) // 2) - 2), INK)
    for i, image in enumerate(images):
        y, x = divmod(i, 2)
        result.paste(image, (x * (w + 2), y * (h + 2)))
    return result


def render(folder, master, out, *, first, last, frame, name="draft", width=480):
    source, info, report = checked(folder)
    root = child(folder, name)
    audit = read(root / "verified.json")
    if (
        digest(master) != audit["sha256"]
        or audit["source_sha256"] != report["sha256"]
        or digest(root / "review.json") != audit["review_sha256"]
    ):
        raise ValueError("Verify the master and matching project first.")
    if (
        not 1 <= first <= frame <= last <= info["count"]
        or last - first >= 240
        or not 240 <= width <= 960
    ):
        raise ValueError("Use 1–240 source frames and 240–960 px per panel.")
    if str(frame) not in audit["changed_pixels"]:
        raise ValueError("Choose a patched frame for the four-panel sheet.")
    tb = Fraction(info["time_base"])
    if Fraction(info["rate"]) != 24 or any(t * tb != Fraction(1, 24) for t in np.diff(info["pts"])):
        raise ValueError("This comparison requires a constant 24 fps source.")
    out.mkdir(parents=True, exist_ok=True)
    target = media.index_video(master)
    size = (width, round(width * info["height"] / info["width"]))
    numbers = range(first, last + 1)
    for speed, tag in [(Fraction(1, 4), "025"), (Fraction(1, 2), "050")]:
        frames = []
        for start in range(first, last + 1, 12):
            batch = range(start, min(start + 12, last + 1))
            original = media.grab(source, info, batch, size)
            repaired = media.grab(master, target, batch, size)
            for n in batch:
                label = f"F{n:03d}"
                canvas = layout(
                    panel(Image.fromarray(original[n]), "BEFORE", label, width),
                    panel(
                        Image.fromarray(repaired[n]),
                        "AFTER",
                        f"{float(speed):g}x   /   {label}",
                        width,
                    ),
                )
                frames.append(
                    canvas.quantize(
                        colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
                    )
                )
        frames[0].save(
            out / f"before-after-{tag}.gif",
            save_all=True,
            append_images=frames[1:],
            duration=delays(len(numbers), speed),
            optimize=False,
            loop=0,
            disposal=2,
        )
    before = media.grab(source, info, [frame])[frame]
    after = media.grab(master, target, [frame])[frame]
    matte_path = root / f"{frame}-matte.png"
    if digest(matte_path) != read(root / "review.json")["mattes"][str(frame)]:
        raise ValueError("Edit mask changed after export.")
    matte = load_mask(matte_path, before.shape)
    diff = (np.abs(before.astype(np.int16) - after) * 3).clip(0, 255).astype(np.uint8)
    cells = [
        (before, "01   ORIGINAL"),
        (after, "02   REPAIRED"),
        (matte, "03   EDIT MATTE"),
        (diff, "04   RGB DIFFERENCE  /  3x"),
    ]
    sheet = layout(
        *(
            panel(Image.fromarray(rgb), title, f"F{frame:03d}", round(width * 1.5))
            for rgb, title in cells
        )
    )
    sheet.save(out / "comparison.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("master", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--name", default="draft")
    parser.add_argument("--first", type=int, default=3)
    parser.add_argument("--last", type=int, default=18)
    parser.add_argument("--frame", type=int, default=7)
    parser.add_argument("--width", type=int, default=480)
    render(**vars(parser.parse_args()))


if __name__ == "__main__":
    main()
