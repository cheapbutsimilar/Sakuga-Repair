"""Offline animation repair. All ranges are inclusive and start at frame 1."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__


def parser():
    cli = argparse.ArgumentParser(prog="sakuga-repair", description=__doc__)
    cli.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = cli.add_subparsers(dest="command", required=True)

    def command(name, help_text, folder=True):
        p = commands.add_parser(name, help=help_text, description=help_text)
        if folder:
            p.add_argument("folder", type=Path, help="Local project directory")
        return p

    def mode(p, default=None):
        p.add_argument(
            "--mode",
            choices=["character", "background", "both"],
            default=default,
            help="Foreground mask, its inverse or both layers",
        )

    def endpoints(p, positional=False):
        for key in ("first", "last"):
            p.add_argument(key if positional else "--" + key, type=int)

    def models(p):
        p.add_argument("--models", type=Path, help="Local SAM 2 Tiny ONNX folder")

    def scan_options(p):
        p.add_argument(
            "--aggressive",
            action="store_true",
            help="Also flag local contour excursions and milder blur",
        )

    def strength(p):
        p.add_argument(
            "--strength",
            choices=["normal", "aggressive"],
            default="normal",
            help="Relax donor similarity and affine limits with aggressive",
        )

    def draft_options(p):
        strength(p)
        mode(p)
        endpoints(p)
        models(p)
        p.add_argument(
            "--cv-polish", action="store_true", help="Clean soft ink within the edit mask"
        )
        p.add_argument(
            "--from-review",
            action="store_true",
            help="Use donor decisions with masks or explicit boxes",
        )

    command("demo", "Build and verify the offline 24 fps Harbor Run example in a fresh directory.")
    p = command("scan", "Analyze a source into a fresh project and rank damage candidates.")
    p.add_argument("source", type=Path)
    scan_options(p)
    p = command("review", "Show per-exposure decisions or record one full exposure.")
    p.add_argument("first", nargs="?", type=int)
    p.add_argument("last", nargs="?", type=int)
    p.add_argument("label", nargs="?", choices=["keep", "donor", "redraw", "occlusion", "unsure"])
    p.add_argument("--reason")
    p.add_argument(
        "--route", choices=["keep_original", "neighbor_copy", "smear_preserve", "ai_repaint"]
    )
    p.add_argument(
        "--box", dest="boxes", action="append", nargs=4, type=int, metavar=("X", "Y", "W", "H")
    )
    p.add_argument("--replace", action="store_true")
    p.add_argument(
        "--proposals", action="store_true", help="Include scan suggestions and effective routes"
    )
    p = command("mask", "Supply a character mask or pick a point on the first frame of a drawing.")
    p.add_argument("first", type=int)
    opts = p.add_mutually_exclusive_group(required=True)
    opts.add_argument("--image", type=Path)
    opts.add_argument("--point", type=int, nargs=2, metavar=("X", "Y"))
    p.add_argument("--replace", action="store_true")
    models(p)
    p = command("pack", "Write row-major 2x2 PNG sheets and a jobs.json recipe.")
    endpoints(p, True)
    mode(p, "character")
    p.add_argument("--name", default="redraw")
    p = command(
        "draft", "Assemble PNG patches, mattes and review.json. Never calls an image service."
    )
    p.add_argument("jobs", type=Path, nargs="?")
    p.add_argument("--name", default="draft")
    draft_options(p)
    for cmd, help_text in [
        ("export", "Write and verify a lossless MOV, or make a lossy MP4 preview."),
        ("verify", "Re-decode a MOV and check RGB, masks, presentation times and audio."),
    ]:
        p = command(cmd, help_text)
        p.add_argument("output", type=Path)
        p.add_argument("--name", default="draft")
        p.add_argument(
            "--only", type=int, nargs="+", help="Approve these exposure start frames only"
        )
    p = command("run", "Scan, draft and verify a prepared local job in one command.")
    p.add_argument("source", type=Path)
    p.add_argument("jobs", type=Path)
    p.add_argument("output", type=Path)
    models(p)
    mode(p)
    scan_options(p)
    strength(p)
    p.add_argument("--cv-polish", action="store_true")
    p = command("upscale", "Scale a PNG or render a separate video derivative locally.", False)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--engine", choices=["auto", "realesrgan", "waifu2x", "lanczos"], default="auto")
    p.add_argument("--scale", type=int, choices=[2, 4], default=2)
    p = command("ui", "Serve a local review desk. With no folder, open the built-in demo.", False)
    p.add_argument("folder", type=Path, nargs="?")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-open", action="store_true", help="Do not open the default browser")
    p.add_argument("--name", help="Draft subfolder to preview (default: last active draft)")
    models(p)
    return cli


def dispatch(command, **args):
    from . import actions, engine, exposures, review, sheets, verify

    actions.configure()
    if command == "scan":
        return actions.scan_summary(exposures.inspect(**args))
    if command == "pack":
        return sheets.pack(**args)
    if command == "review":
        show = args.pop("proposals")
        if args["first"] is None:
            if (
                any(args[k] is not None for k in ("last", "label", "reason", "route", "boxes"))
                or args["replace"]
            ):
                raise ValueError("Specify first, last, label and --reason to record a review.")
            if show:
                from .storage import checked

                folder = args["folder"]
                return review.effective(folder, checked(folder)[2])
            return review.decisions(args["folder"])
        if not args["label"] or not args["last"] or show:
            raise ValueError("Supply first, last, label and --reason.")
        return review.decide(**args)
    if command == "mask":
        return actions.set_mask(**args)
    if command == "draft":
        return actions.draft_summary(engine.draft(**args))
    if command == "run":
        source = args.pop("source")
        output = args.pop("output")
        if output.suffix.lower() != ".mov" or output.exists():
            raise ValueError("Choose a new .mov master for run.")
        exposures.inspect(args["folder"], source, aggressive=args.pop("aggressive"))
        plan = engine.draft(**args)
        if plan["rejected"]:
            return actions.draft_summary(plan)
        return verify.export(args["folder"], output)
    if command == "export":
        return verify.export(**args)
    if command == "verify":
        return verify.validate(args["folder"], args["output"], args["name"], args["only"])
    if command == "upscale":
        return actions.upscale(**args)
    if command == "demo":
        from .demo import create_demo

        return create_demo(**args)
    if command == "ui":
        from .web import serve

        return serve(**args)
    raise ValueError("Unknown command")


def main(argv=None):
    args = vars(parser().parse_args(argv))
    try:
        result = dispatch(**args)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if isinstance(result, dict) and result.get("rejected") else 0
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, TimeoutError) as exc:
        print(f"sakuga-repair: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
