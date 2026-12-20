# Desktop roadmap · Tauri 2

The 0.1.0 release ships a loopback web desk, a Python CLI and an MCP stdio server. Tauri is planned. No Rust or Node toolchain is needed today.

## 1. Freeze the engine contract

- Version project schemas and sample responses before adding a second host.
- Put scan, draft, export and verify behind a supervised sidecar with progress, cancellation and structured errors over stdio. Keep RGB composition and verification in Python.
- Gate the milestone on opening a CLI project, applying edits and verifying an identical set of changed pixels from both hosts.

## 2. Wrap the current desk

- Bundle the same HTML, CSS, icons and JavaScript with Tauri 2. Use an explicit command allowlist and scope capabilities to the selected folder. Remove browser upload copies in favor of native, permission-scoped file selection.
- Replace the loopback transport with a narrow bridge. Serve bounded frame previews through a local asset protocol. Keep full-size alpha in source coordinates and decode originals for export.
- Support drag and drop, project reopening, native save dialogs, DPI-aware shortcuts and recovery of unsaved brush strokes. Handle a cancelled render without publishing an incomplete file.

## 3. Package and validate

- Start with Windows x64 and WebView2. Validate long and non-ASCII paths, CPU-only operation, missing FFmpeg, multiple audio tracks and offline installs before expanding to macOS and Linux.
- Audit FFmpeg codec and redistribution terms per build. Verify sidecar signatures. Keep optional ONNX weights and NCNN tools separate with explicit license and checksum information.
- Run the same synthetic RGB, PTS, audio, sheet and UI tests against installed builds. Test updates and rollback on clean machines before signing a public release.

The first desktop release should preserve project portability, human review and local sheet exchange. A desktop wrapper does not change the no-paid-provider policy.
