# Deleted-Photo Filtering

Photos you've deleted on the iPhone (moved to "Recently Deleted") still physically exist in `/DCIM/` for ~30 days. CineFetch hides them so you don't re-import trash.

## How deleted photos are detected

There's no filesystem marker for a deleted photo; the trashed state lives only in the iPhone's photo database, `/PhotoData/Photos.sqlite`. CineFetch:

1. Downloads `Photos.sqlite` from the device.
2. Queries `SELECT ZDIRECTORY, ZFILENAME FROM ZASSET WHERE ZTRASHEDSTATE != 0`.
3. Builds a set of trashed keys as **directory + basename (no extension)** and excludes matching files from scans / prunes them from the grid.

## Live Photos

A Live Photo is a still (`IMG_0532.JPG`) plus a paired video (`IMG_0532.MOV`) that share a base name on disk. The database only records the *still's* filename as trashed, never the `.MOV`. That's why matching is done by **basename, not full filename**: deleting a Live Photo excludes both its still and its paired video. Standalone deleted videos are listed in the DB directly and match the same way.

## The catch: the DB is ~500 MB

Downloading a half-gig database on every scan would be far too slow, so CineFetch only re-downloads it **when it has actually changed**, detected via a cheap signature:

- The signature is the size + modified-time of `Photos.sqlite` **and** its write-ahead log (`Photos.sqlite-wal`).
- Deleting (or adding) photos modifies the DB, which bumps the signature.
- On a scan, if the signature matches the cached one, the cached trashed list is used instantly (~70 ms). If it changed, the DB is re-downloaded and re-queried (~15–20 s, once), then cached.

The signature and trashed list are persisted to `.cinefetch_cache/trashed_<udid>.json`, so the filter survives server restarts.

## Flow

```
scan ──► filter with cached trashed set (instant, may be one step stale)
     ──► /api/trashed ──► signature changed? ─ yes ─► re-download DB, re-query
                                             └ no ──► return cached set
     ──► frontend prunes any newly-deleted files from the grid
```

The DB check runs **after** the grid is shown, so it never blocks scanning. If you just deleted photos, they briefly appear, then drop out of the grid within ~20 s once the refreshed list arrives.

## If deleted photos still show

- Give it ~20 s after scanning; the DB refresh runs in the background.
- Make sure the iPhone is unlocked (AFC can't read the DB otherwise).
- Force a full refresh by deleting `.cinefetch_cache/trashed_<udid>.json` and re-scanning.

## Also excluded

Non-media entries in `/DCIM/` (e.g. `ispRegDump.bin`) and hidden files are skipped during scanning.
