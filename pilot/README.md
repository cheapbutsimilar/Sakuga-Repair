# Timing regression fixtures

These two files contain only numerical measurements from 720 transitions per clip. They contain no frames, paths, audio, prompts or links to source media. The labels A and B are fixture identifiers.

- A, frames 421–462, must yield 21 drawings.
- B, frames 144–146, must yield one drawing on threes.
- B, frames 535–542, must yield four drawings on twos. A request for 536 alone must fail.
- B, frame 525, must be a cut candidate. Frames 596–617 must stay in one shot.

Run `uv run pytest -q test_cel.py`. These regression fixtures are inputs to `analyze` only. For a complete project with media, run `uv run sakuga-repair demo work-demo`.
