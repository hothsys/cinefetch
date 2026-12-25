<p align="center">
  <img src="logo.svg" alt="Cinefetch logo" width="220">
</p>

<h1 align="center">CineFetch</h1>

<p align="center"><em>A local web app for importing photos and videos from SD/CF cards and iPhones to a folder on your Mac, as lossless byte-for-byte copies.</em></p>

CineFetch reads iPhones over USB and any mounted card, shows the library as a fast grid grouped by year, and copies what you select with optional renaming and post-copy verification. It exists because Lightroom and macOS Image Capture do not reliably detect iPhones and choke on libraries with thousands of files. It handles RAW, HEIC, JPEG, PNG, TIFF and video, never transcodes, and runs as a plain HTML/JS frontend on a Python backend.

## Quick Start

Requires Python 3.11+ and `ffmpeg` (for video thumbnails: `brew install ffmpeg`).

First, pick the download that matches what you want to do:

| | Release ZIP | Source checkout |
| --- | --- | --- |
| Run CineFetch from the folder you unzipped or cloned | Yes, with `./server.sh` | Yes, with `./server.sh` |
| Applications folder icon and start at login | No: the install and uninstall scripts are not in the release ZIP | Yes: `sudo ./scripts/install.sh` (undo with `sudo ./scripts/uninstall.sh`) |

### Release ZIP

Unzip the release, then run CineFetch from that folder with `server.sh`. These are the supported commands:

```bash
./server.sh start    # set up on first run, start in the background, open the browser
./server.sh stop     # shut it down
./server.sh restart  # stop, then start again
./server.sh status   # show whether it is running
./server.sh logs     # follow this run's log
```

The first start creates `.venv` and installs the requirements into it (about a minute).

Your browser opens at **http://localhost:8080** (change the port with `APP_PORT` in `app.conf`). Connect an iPhone (unlocked and trusted) or insert a card, pick the volume and click **Scan**. Browse by year, select files, set an output folder, optionally choose a rename pattern, and click **Import**.

### Source checkout

A source checkout supports the same `./server.sh` commands as the release ZIP. It also includes the install and uninstall scripts, which are not in the release ZIP.

To get CineFetch in your Applications folder and start it at login, run `sudo ./scripts/install.sh` from the source checkout (undo with `sudo ./scripts/uninstall.sh`). See [Installation](docs/installation.md) for the step-by-step version.

## Screenshots

| Library | Lightbox | Import |
| --- | --- | --- |
| ![CineFetch grid of photos after scanning a card, grouped by year](docs/images/library-grid.png) | ![CineFetch lightbox previewing one photo from the grid](docs/images/lightbox.png) | ![CineFetch with all photos selected and ready to import](docs/images/import-ready.png) |

## Documentation

Full documentation lives in the [`docs/`](docs/) folder:

| Page | What it covers |
| --- | --- |
| [Installation](docs/installation.md) | Applications icon, start at login, renaming the app, files and logs |
| [Architecture](docs/architecture.md) | Components, request flow, API endpoints |
| [Supported formats](docs/supported-formats.md) | Every extension the app handles |
| [iPhone transfer (AFC)](docs/iphone-transfer.md) | How it works and the speed ceiling |
| [Importing & renaming](docs/importing.md) | The bulk copy pipeline and rename tokens |
| [Thumbnails](docs/thumbnails.md) | Per-format generation and orientation handling |
| [Caching](docs/caching.md) | Every cache layer and how to clear it |
| [Deleted-photo filtering](docs/deleted-photos.md) | How "Recently Deleted" is excluded |
| [Troubleshooting](docs/troubleshooting.md) | Common issues and fixes |

## License

This project is licensed under the MIT License, see the
[LICENSE](LICENSE) file for details.

---

Built with [Claude Code](https://claude.com/claude-code).
