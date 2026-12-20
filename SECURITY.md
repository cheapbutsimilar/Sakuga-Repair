# Security and media handling

Use a trusted local folder for each MCP session. The server accepts relative paths under its configured root. Avoid shared writable roots or untrusted model files and executables. Inspect third-party job JSON and returned PNGs before use. Keep FFmpeg, the browser and Python dependencies up to date.

The browser desk binds to IPv4 loopback. It checks the host, browser origin and a per-session request header on writes. It is intended for one editor on a trusted machine. Keep it off public networks. Local imports create a copy beside the active project. Deleting a temporary copy or project is a separate user action.

Run the installer for optional model files only if you choose to download them. After installation, scan, masking, drafting and export work offline. Choosing to send a sheet to another editor is your own data transfer. A sheet may contain a full frame, including background material.

For a security issue, use private vulnerability reporting on the project repository when available. Share the version, operating system and smallest synthetic reproduction. Keep real footage, prompts, local paths and credentials out of issues, example data, screenshots and logs.
