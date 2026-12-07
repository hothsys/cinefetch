# Thumbnails

Generating grid thumbnails from a phone over USB is the trickiest part of the app, because different formats hide their previews in different places. All of this is in `app/thumbnails.py`.

## Per-format strategy

| Format | How the thumbnail is made |
|---|---|
| **JPEG** | Parse the JPEG markers, extract the embedded EXIF thumbnail from the first APP1 segment, reading only ~128 KB rather than the whole file |
| **HEIC** | Decode with pillow-heif; grid sizes use the embedded HEIC thumbnail when it is large enough (shrink first, then rotate), otherwise a full decode; orientation handled specially (see below) |
| **PNG / TIFF** | Decode with Pillow (partial reads tolerated via `LOAD_TRUNCATED_IMAGES`) |
| **DNG / RAW (with preview)** | Parse the TIFF/DNG header for the embedded JPEG preview strip and read just those bytes |
| **DNG / ProRAW (no preview)** | Scan for the largest embedded **color** JPEG; if none (48 MP ProRAW stores only grayscale maps), demosaic with rawpy |
| **Video** | Extract one frame with ffmpeg from a head+tail read (see below) |

Grid requests are small (128 px); the lightbox requests a large size (1600 px), which is what triggers on-demand demosaicing for big ProRAW files.

## Why formats are hard

- **JPEG stretched thumbnails**: some iPhone JPEGs store a *square* EXIF thumbnail of a non-square photo. The app reads the real dimensions from EXIF `PixelXDimension`/`PixelYDimension` and un-squashes the thumbnail to the correct aspect ratio.
- **HEIC orientation**: HEIC stores rotation in two places: the container `irot` box (which pillow-heif applies on decode) and a legacy EXIF orientation tag (which it doesn't). The app checks for an `irot` box: if present, the pixels are already upright; if absent, it applies the EXIF orientation. Using only one signal rotates half the photos wrong.
- **iPhone MOV `moov` at the end**: iPhone videos are laid out `ftyp → mdat → … → moov`. ffmpeg needs the `moov` index, which is at the very end. The app reads the head (frame data) + tail (moov via `FILE_SEEK`), rewrites the truncated `mdat` size, and appends `moov`, extracting a frame from ~11 MB instead of a 100 MB+ download.
- **ProRAW without a color preview**: some ProRAW files embed only grayscale gain/depth maps, so a color thumbnail requires demosaicing the raw. Files ≤55 MB are demosaiced for the grid (once, then cached and pre-warmed during idle); the heaviest 48 MP ProRAW Max files (~75 MB+) show a placeholder in the grid and demosaic on-demand when opened in the lightbox.

## Caching

Generated thumbnails are cached at three layers so this expensive work happens once. See [Caching](caching.md). In short: in-memory LRU → on-disk (`.cinefetch_cache/thumbnails/`) → generate.

## Loading behavior (frontend)

- **Lazy**: only visible grid cells request thumbnails, capped at 8 concurrent, with stale (scrolled-past) requests dropped from the queue.
- **Idle warming**: when nothing on screen is loading, a low-priority task pre-generates the rest of the current year's thumbnails so scrolling ahead is instant. It pauses the moment you scroll or start an import.
