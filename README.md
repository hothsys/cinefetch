# CineFetch

*A local web app for importing photos and videos from mounted volumes (SD cards, CF cards, and iPhones) to a folder on your Mac. Lossless, byte-for-byte copies with optional renaming.*

Built because Lightroom and macOS Image Capture don't reliably detect iPhones and choke on libraries with thousands of files.

## Why

- **Detects everything:** SD/CF cards (via `/Volumes/`) and iPhones (via AFC), automatically.
- **Handles huge libraries:** virtual-scrolling grid plus an on-disk thumbnail cache stay fast at 10,000+ files.
- **Lossless import:** byte-for-byte copy with post-copy integrity verification. No transcoding, ever.
- **Every format:** RAW (ARW/NEF/CR2/CR3/DNG/RAF/ORF/RW2), HEIC, JPEG, PNG, TIFF, and video (MOV/MP4/MTS/AVI).
- **Web app:** a plain HTML/JS frontend with a Python backend, so it survives macOS upgrades.

## Quick Start

Requires Python 3.10+ and `ffmpeg` (for video thumbnails: `brew install ffmpeg`).

1. **Install dependencies:**
   ```bash
   pip3 install -r requirements.txt
   ```

2. **Run it:**
   ```bash
   python3 run.py
   ```
   Your browser opens automatically at **http://localhost:8080** (change the
   port with `APP_PORT` in `app.conf`).

3. **Import:**
   - Connect an iPhone (unlocked & trusted) or insert an SD/CF card.
   - Pick the volume from the dropdown and click **Scan**.
   - Browse by year in the sidebar, select photos/videos, set an output folder, choose a rename pattern (optional), and click **Import**.

## Install as a Mac app (starts at login)

To get **CineFetch in your Applications folder** and have the server **start
automatically when any user logs in**:

```bash
sudo ./scripts/install.sh
```

That builds `/Applications/CineFetch.app` (a self-contained bundle with its own
Python virtualenv and icon, available to every user on the Mac) and installs a
`launchd` login agent at `/Library/LaunchAgents/com.cinefetch.server.plist`.
The server starts immediately and at every subsequent login; clicking the
Applications icon just opens the UI.

To remove it:

```bash
sudo ./scripts/uninstall.sh          # keeps caches and logs
sudo ./scripts/uninstall.sh --purge  # deletes them too
```

**[Installation](docs/installation.md)** documents the whole process step by
step, including how to do each step by hand, how to verify it, how to start and
stop the service, and what to do when something goes wrong.

## Screenshots

| Library | Lightbox | Import |
| --- | --- | --- |
| ![CineFetch grid of photos after scanning a card, grouped by year](docs/images/library-grid.png) | ![CineFetch lightbox previewing one photo from the grid](docs/images/lightbox.png) | ![CineFetch with all photos selected and ready to import](docs/images/import-ready.png) |

## Features

| Feature | Detail |
|---|---|
| 📱 iPhone import | Reads the camera roll directly over USB (AFC), no Photos sync needed |
| 💳 SD / CF cards | Any mounted volume under `/Volumes/` |
| 🗂 Year taxonomy | Left sidebar groups the library by capture year, newest first |
| 🖼 Thumbnail grid | Lightroom-style grid with lazy loading and virtual scrolling |
| 👁 Lightbox preview | Full-resolution preview with keyboard navigation |
| ✅ Select & filter | Click / shift-click / select-all, filter by All / RAW / Photos / Videos |
| ✏️ Rename patterns | Visual template builder: `{date}`, `{datetime}`, `{counter}`, `{prefix}`, `{original}` |
| 🔁 Lossless copy | Byte-for-byte with size verification; partial files cleaned up on error |
| ⚡ Parallel import | Multiple concurrent copies, saturating the transport bandwidth |
| 🗑 Deleted-photo filter | Excludes photos in the iPhone's "Recently Deleted" |
| 💾 Persistent caches | Thumbnails cached to disk so they survive restarts |
| 🚀 Launch at login | Optional install as a real Mac app with a `launchd` agent |

## Documentation

- [Installation](docs/installation.md): Applications icon + auto-start at login, step by step
- [Architecture](docs/architecture.md): components, request flow, API endpoints
- [Supported formats](docs/supported-formats.md): every extension the app handles
- [iPhone transfer (AFC)](docs/iphone-transfer.md): how it works and the speed ceiling
- [Importing & renaming](docs/importing.md): the bulk copy pipeline
- [Thumbnails](docs/thumbnails.md): per-format generation and orientation handling
- [Caching](docs/caching.md): every cache layer and how to clear it
- [Deleted-photo filtering](docs/deleted-photos.md): how "Recently Deleted" is excluded
- [Troubleshooting](docs/troubleshooting.md): common issues and fixes

## Files and logs

| What | Run from a checkout | Installed in `/Applications` |
|---|---|---|
| Log | `cinefetch.log` (project root) | `~/Library/Logs/CineFetch/cinefetch.log` |
| Caches | `.cinefetch_cache/` | `~/Library/Caches/CineFetch/` |

Both can be pointed elsewhere with `CINEFETCH_LOG_DIR` and `CINEFETCH_CACHE_DIR`.

## Configuration

`app.conf` is the single source of truth for the application's name:

```
APP_NAME="CineFetch"
APP_SLUG="cinefetch"
APP_PORT="8080"
```

The Python backend reads it via `app/config.py`, the install scripts source it
via `scripts/_config.sh`. Log filename, cache directory, logger namespace,
environment-variable names, the macOS bundle, the launchd agent label, and the
server URL all derive from those three lines, so renaming the app or moving it
to another port is a one-file edit rather than a search-and-replace. Re-run
`sudo ./scripts/install.sh` to apply a change to an installed copy.

The only hardcoded copies are the `<title>` and `<h1>` in
`static/index.html` (a static file, no template step) and the prose in these
docs. See [Renaming the application](docs/installation.md#renaming-the-application).

## License

This project is licensed under the MIT License, see the
[LICENSE](LICENSE) file for details.

---

Built with [Claude Code](https://claude.com/claude-code).
