"""Local MCP stdio entry point. All caller paths are relative to the chosen workspace."""

import argparse
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from . import actions, engine, exposures, review, sheets, verify
from .storage import checked, inside

Mode = Literal["character", "background", "both"]
Label = Literal["keep", "donor", "redraw", "occlusion", "unsure"]


def create_server(workspace: Path, models: Path | None = None):
    actions.configure()
    workspace = workspace.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("Choose a local workspace directory.")
    server = FastMCP(
        "Sakuga-Repair",
        instructions=(
            "Local files only. Use relative paths under --root. Frame numbers start at 1. "
            "Review complete exposures. Only draft and export after human selection. "
            "For repaint, pack a PNG sheet and wait for an artist's return."
        ),
        log_level="ERROR",
    )

    def local(path):
        return inside(workspace, path)

    def project(path):
        folder = local(path)
        checked(folder, boundary=workspace)
        return folder

    @server.tool()
    def demo(folder: str = "work-demo") -> dict[str, Any]:
        """Run the offline 24 fps sample into a new folder and return the RGB audit."""
        from .demo import create_demo

        return create_demo(local(folder))

    @server.tool()
    def scan(source: str, folder: str, aggressive: bool = False) -> dict[str, Any]:
        """Scan a local clip into a new project. Returns ranked candidate start frames."""
        return actions.scan_summary(
            exposures.inspect(local(folder), local(source), aggressive=aggressive)
        )

    @server.tool()
    def status(folder: str, first: int = 1, limit: int = 16) -> dict[str, Any]:
        """List complete drawings, scan evidence and overrides from a frame, up to 100."""
        if not 1 <= limit <= 100 or first < 1:
            raise ValueError("Use a positive frame and 1 to 100 exposures.")
        path = local(folder)
        _, _, report = checked(path, boundary=workspace)
        items = review.effective(path, report)
        return {
            "frames": report["video"]["count"],
            "candidates": report["candidates"],
            "exposures": [i for i in items if i["last"] >= first][:limit],
        }

    @server.tool()
    def decide(
        folder: str,
        first: int,
        last: int,
        label: Label,
        reason: str,
        boxes: list[list[int]] | None = None,
        smear: bool = False,
        replace: bool = False,
    ) -> dict[str, Any]:
        """Record a decision only. For a smear use keep + smear. Donor boxes use x,y,w,h."""
        return review.decide(
            project(folder),
            first,
            last,
            label,
            reason,
            boxes=boxes,
            route="smear_preserve" if smear else None,
            replace=replace,
        )

    @server.tool()
    def mask(
        folder: str,
        first: int,
        image: str | None = None,
        point: tuple[int, int] | None = None,
        replace: bool = False,
    ) -> dict[str, Any]:
        """Set a character mask from a grayscale PNG or click [x,y] in source pixels."""
        return actions.set_mask(
            project(folder),
            first,
            image=local(image) if image else None,
            point=point,
            models=models,
            replace=replace,
        )

    @server.tool()
    def pack(
        folder: str, first: int, last: int, mode: Mode = "character", name: str = "redraw"
    ) -> dict[str, Any]:
        """Write 2x2 input PNGs under folder/name. Stop for external edits. No network calls."""
        return sheets.pack(project(folder), first, last, name, mode)

    @server.tool()
    def draft(
        folder: str,
        jobs: str | None = None,
        name: str = "draft",
        mode: Mode | None = None,
        cv_polish: bool = False,
        first: int | None = None,
        last: int | None = None,
        from_review: bool = False,
        strength: Literal["normal", "aggressive"] = "normal",
    ) -> dict[str, Any]:
        """Build a new draft using a jobs path, donor decisions, or a masked CV range."""
        plan = engine.draft(
            project(folder),
            local(jobs) if jobs else None,
            name,
            mode=mode,
            models=models,
            cv_polish=cv_polish,
            first=first,
            last=last,
            from_review=from_review,
            strength=strength,
        )
        return actions.draft_summary(plan)

    @server.tool()
    def export(
        folder: str, output: str, name: str = "draft", only: list[int] | None = None
    ) -> dict[str, Any]:
        """Export a new MOV and verify it. Optional only contains approved start frames."""
        return verify.export(project(folder), local(output), name, only)

    @server.tool(name="verify")
    def validate(
        folder: str, video: str, name: str = "draft", only: list[int] | None = None
    ) -> dict[str, Any]:
        """Verify decoded frames, masks, timestamps and audio against the source."""
        return verify.validate(project(folder), local(video), name, only)

    @server.tool()
    def upscale(
        source: str,
        output: str,
        engine: Literal["auto", "realesrgan", "waifu2x", "lanczos"] = "auto",
        scale: Literal[2, 4] = 2,
    ) -> dict[str, Any]:
        """Write a separate enlarged PNG, MOV or MP4. Local Lanczos fallback is reported."""
        return actions.upscale(local(source), local(output), engine, scale)

    return server


def main():
    parser = argparse.ArgumentParser(prog="sakuga-repair-mcp", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Working media directory")
    parser.add_argument("--models", type=Path, help="Optional, trusted SAM 2 Tiny model directory")
    args = parser.parse_args()
    create_server(args.root, args.models).run(transport="stdio")


if __name__ == "__main__":
    main()
