# Caching

Reading and decoding files off an iPhone is slow (~40 MB/s, plus RAW/video decode), so CineFetch caches aggressively at every layer. The goal: the expensive work happens **once per file, ever**.

## Cache layers

| Cache | Location | Survives restart? | What it stores |
|---|---|---|---|
| Thumbnail (memory) | Two `OrderedDict` LRUs capped by bytes: grid 64 MB, preview 256 MB | ❌ | Recently used grid thumbnails (size 128) and lightbox previews (larger sizes) |
| Thumbnail (disk) | `.cinefetch_cache/thumbnails/{grid,preview}/<year>/*.jpg` | ✅ | All generated thumbnails, 75 MB grid and 25 MB preview |
| Thumbnail (browser) | Browser HTTP cache (`Cache-Control: max-age`) | browser-managed | Thumbnail responses, keyed by URL |
| Deleted-photos list | `.cinefetch_cache/trashed_<udid>.json` (+ memory) | ✅ | Trashed paths + DB signature |
| Output directory | Browser `localStorage` | ✅ | Last-used import folder |

> No IndexedDB is used. The browser side relies on the standard HTTP cache.

## How a thumbnail request resolves

```
GET /api/thumbnail
  → in-memory LRU?  → return
  → on-disk cache?  → load into memory, return
  → generate (read from device + decode) → write to memory + disk → return
```

## Disk cache details

- **Layout**: organized into year subfolders mirroring the UI taxonomy: `.cinefetch_cache/thumbnails/<grid|preview>/<year>/<hash>.jpg` (files with no usable capture date go in `unknown/`). The capture year is passed from the frontend (which already has it) as a `?year=` query param, so no extra device round-trips.
- **Key**: SHA-1 of `path + size` (the filename). DCIM files are immutable, so the path uniquely identifies content; the year only chooses the folder.
- **Old layout**: files from before the split (`thumbnails/<year>/*.jpg`, `thumbnails/unknown/*.jpg`) are deleted once at startup.
- **Cap**: 100 MB total, split 75 MB grid and 25 MB preview. Each class is checked every 100 writes of that class; when over its cap, its oldest files are evicted down to 80% of that cap. A full preview cache never evicts grid thumbnails. The memory caps are code constants, not settings.
- **Atomic writes**: written to a `.tmp` file then renamed, so a crash can't leave a corrupt entry.

## Browser cache + cache-buster

Thumbnails are served `max-age=86400`, but the frontend appends a per-session `?v=<timestamp>` to every thumbnail URL. Within a session, scroll-back is instant (served from the browser cache, zero server requests); a new session gets a fresh buster and re-validates. This is what makes fast scrolling smooth without ever showing stale images.

## Clearing the cache

- **Clear Cache button** (top-right of the header) wipes the thumbnail cache (disk + memory) and reloads with a fresh cache-buster. Use this if a thumbnail looks wrong.
- **Delete `.cinefetch_cache/`** nukes everything, including the deleted-photos list. Rebuilt on the next scan.
- **Hard refresh** (Cmd+Shift+R) clears the browser's HTTP cache side.

## Where the cache directory lives

Run from a checkout, it's `.cinefetch_cache/` beside the code (git-ignored).
Installed as `/Applications/CineFetch.app`, the bundle is root-owned and not
writable, so the cache moves to `~/Library/Caches/CineFetch/`, one per user, so
one account never sees another's thumbnails. `app/paths.py` picks between them,
and `CINEFETCH_CACHE_DIR` overrides both. See [Installation](installation.md).

The directory name and the environment variable both derive from `app.conf`, so
renaming the app renames them too. See
[Application identity](architecture.md#application-identity).
