# Importing & Renaming

The bulk copy pipeline lives in `app/importer.py`. Design goals: **lossless, correct, and as fast as the transport allows.**

## Copy pipeline

1. The frontend POSTs the selected file paths, output directory, and rename options to `/api/import`; it gets back a job id and subscribes to `/api/import/{job_id}/progress` (SSE).
2. `import_files()` spawns one async task per file, gated by a semaphore of **`PARALLEL_COPIES` (default 6)** concurrent copies.
3. Each file is copied byte-for-byte:
   - **iPhone (AFC)**: `copy_ios_file()` streams the file over a pooled connection in 8 MB chunks and verifies the byte count matches the source.
   - **SD / CF (filesystem)**: `shutil.copy2` in a worker thread (preserves timestamps), then a size check.
4. Progress (completed count, current filename, errors) streams back over SSE.

Parallelism is tuned to saturate the transport; for iPhone that's the ~40 MB/s AFC ceiling (see [iPhone transfer](iphone-transfer.md)); adding more copies beyond ~6 doesn't help.

## Integrity

- Every copy is verified: AFC by bytes-written vs. source size, filesystem by `getsize` comparison.
- Each file is written under a hidden temporary name (`.cinefetch-partial-*.tmp`) and renamed only once it is complete, so a file under its final name is never truncated, even if the app is stopped mid-copy.
- On an error or cancellation the temporary file is deleted. If the app is killed, it stays behind, hidden, and is safe to delete.
- No transcoding: the bytes on disk are identical to the bytes on the device/card.

## Collision handling

Two files can legitimately share a name (e.g. `IMG_0001.JPG` exists in multiple DCIM folders). Each destination stem is reserved in the output folder while the photo and its sidecars copy. That keeps overlapping imports, even in separate processes, from overwriting each other. The second import uses a suffix such as `IMG_0001_1.JPG`. A failed copy removes its partial output and releases the reservation so a retry can use the original name if it is free. The reservation is a file lock, so it is also released if the app is stopped. Disks without file locks use a `.cinefetch-claim-*.dir` folder instead: if the app is stopped there, the folder stays and a re-import of that file gets a `_1` suffix until the folder is deleted.

A media file and its sidecars (`.AAE`, `.THM`, `.XMP`) are reserved as one unit: a stem only counts as free when the media name and every sidecar name on that stem are free. An existing orphan sidecar with no matching media, or a second media file sharing the stem (`IMG_0001.JPG` and `IMG_0001.HEIC`), moves the whole new pair to the next suffix, so existing files are never overwritten and each imported media file keeps sidecars on its own stem.

## Renaming

Use the **Custom pattern** builder in the UI, or pick a preset. Tokens:

| Token | Expands to |
|---|---|
| `{original}` | Original filename (without extension) |
| `{date}` | Capture date, default `YYYYMMDD` (iPhone files use the device file's timestamp; EXIF is read for local files only) |
| `{datetime}` | `YYYYMMDD_HHMMSS` |
| `{counter}` | Sequential number, zero-padded (e.g. `0001`) |
| `{prefix}` | A custom prefix you type |

Notes:

- **Sequence numbering is parallel-safe.** The counter is derived from each file's index in your selection (deterministic), not copy-completion order, so concurrent copies still produce correct, gap-free sequence numbers.
- `{date}`/`{datetime}` read EXIF only when the pattern actually contains them, so counter-only renames don't pay the cost of opening every image. For iPhone files the date is the DCIM file's own timestamp (set by the camera at save time); EXIF is read for files on mounted volumes only.
- Empty pattern = original filenames, unchanged.

## Cancellation

`/api/import/{job_id}/cancel` sets a flag the copy loop checks between files; in-flight copies finish, then the job stops and reports how many completed.

## During import

The frontend pauses background thumbnail cache-warming while an import runs, so the copy gets the full connection pool instead of competing with thumbnail generation.
