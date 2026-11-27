# Both Debian targets (amd64 and arm64) use this multi-architecture Debian 13 (trixie) / Rust image.
# Release 2.0.0 builds the Tauri v2 WebKitGTK shell (`desktop-tauri/`) plus the slim Python Sidecar
# (`UltraKBDaemon`). Retired PySide6/Qt XCB build dependencies have been removed.
FROM ghcr.io/astral-sh/uv:0.11.13@sha256:841c8e6fe30a8b07b4478d12d0c608cba6de66102d29d65d1cc423af86051563 AS uv
FROM rust:1.95.0-trixie@sha256:f49565f188ee00bc2a18dd418183f2c5f23ef7d6e691890517ed341a598f67c3
COPY --from=uv /uv /uvx /usr/local/bin/

# Freeze the Debian package universe as well as the base image.
RUN rm /etc/apt/sources.list.d/debian.sources \
    && printf '%s\n' 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20260901T000000Z/ trixie main' > /etc/apt/sources.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential python3 git ca-certificates curl wget file pkg-config patchelf \
        libwebkit2gtk-4.1-dev libjavascriptcoregtk-4.1-dev libsoup-3.0-dev \
        libgtk-3-dev libayatana-appindicator3-dev librsvg2-dev libssl-dev libxdo-dev \
        libglib2.0-0t64 libdbus-1-3 libfontconfig1 libsqlite3-0 \
        nodejs npm libfuse2t64 \
    && npm install -g pnpm@10.33.0 \
    && rm -rf /var/lib/apt/lists/*

# Linux GPU fallback guard for WebKitGTK on headless/VM/older drivers (Release 2.0.0 D6).
ENV PYTHONUTF8=1 CARGO_BUILD_JOBS=2 WEBKIT_DISABLE_DMABUF_RENDERER=1 APPIMAGE_EXTRACT_AND_RUN=1
WORKDIR /workspace
