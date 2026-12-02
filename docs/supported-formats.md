# Supported Formats

The file-type classification lives in `app/models.py`. A file is included in a scan only if its extension (case-insensitive) is in one of these sets.

## RAW

`.arw` (Sony) · `.nef` (Nikon) · `.cr2` / `.cr3` (Canon) · `.dng` (Adobe / Apple ProRAW) · `.raf` (Fujifilm) · `.orf` (Olympus) · `.rw2` (Panasonic)

Thumbnails come from the embedded JPEG preview when present; Apple ProRAW without a color preview is demosaiced. See [Thumbnails](thumbnails.md).

## Standard images

`.jpg` / `.jpeg` · `.png` · `.heic` / `.heif` · `.tiff` / `.tif`

## Video

`.mov` · `.mp4` · `.mts` · `.avi`

Video thumbnails are a single extracted frame (via ffmpeg). iPhone `.mov` files store their index (`moov` atom) at the end, so the app reads the head + tail to extract a frame without downloading the whole file. See [Thumbnails](thumbnails.md).

## Adding a format

Add the extension to the appropriate set (`RAW_EXTENSIONS`, `STANDARD_EXTENSIONS`, or `VIDEO_EXTENSIONS`) in `app/models.py`. The scanner, thumbnailer, and importer all key off these sets.

## Notes

- **Lossless always.** Copying is byte-for-byte regardless of format; the app never transcodes or re-encodes the files it imports. Thumbnails are a separate, throwaway rendering.
- Extension classification is by suffix only, so a mislabeled file may fail to thumbnail but will still copy correctly.
