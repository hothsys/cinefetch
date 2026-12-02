# Troubleshooting

## The iPhone doesn't appear in the dropdown

- Unlock the phone and tap **Trust This Computer** if prompted.
- Make sure it's connected by cable (AFC needs USB).
- Volume detection polls every 2s, so give it a moment.
- Check `cinefetch.log` for AFC connection errors.

## Thumbnails look wrong (rotated, stretched, or blank)

Almost always a **stale cached thumbnail** from before a fix. Click **Clear Cache** (top-right), then hard-refresh the page (Cmd+Shift+R). If it persists, delete `.cinefetch_cache/thumbnails/`.

- **Blank / placeholder on some DNGs**: 48 MP ProRAW has no embedded color preview; the grid shows a placeholder and the real image renders on-demand when you open the lightbox. See [Thumbnails](thumbnails.md).
- **Blank videos**: the app extracts a frame; some clips can't be decoded from a partial read and fall back to a play-button placeholder.

## Deleted photos still show

The deleted-photo list refreshes in the background after a scan and can take ~20 s when the iPhone's photo DB changed. See [Deleted-photo filtering](deleted-photos.md). To force it, delete `.cinefetch_cache/trashed_<udid>.json` and re-scan.

## Scrolling is blank for several seconds

First-time thumbnail generation reads each file off the phone (~40 MB/s) and decodes it, which is unavoidable on first view. Once generated, thumbnails are cached and scroll-back is instant. Idle cache-warming pre-fills sections ahead of you when you pause. See [Caching](caching.md).

## Import is slow

iPhone transfer is capped at **~40 MB/s by the AFC protocol**, not by this app or your cable. See [iPhone transfer](iphone-transfer.md) for why and the numbers. SD/CF cards are not limited this way.

## Video previews take a while to open

Opening a video in the lightbox streams it from the device on demand. Large videos take a few seconds to start.

## Server won't stop / slow to quit

The dev server uses `timeout_graceful_shutdown=1`, so Ctrl+C may log a "Cancel N running task(s)" line as it force-closes long-lived SSE connections. That's expected, not an error.

## ffmpeg not found

Video thumbnails need ffmpeg: `brew install ffmpeg`. Without it, videos show a placeholder but everything else works.

## The app didn't start at login

The `launchd` agent may have failed to load or crashed on startup:

```bash
launchctl print "gui/$(id -u)/com.cinefetch.server" | head -20
```

Check `last exit code`, then restart it with
`launchctl kickstart -k "gui/$(id -u)/com.cinefetch.server"`. Full diagnosis,
including plist permissions and port conflicts, is in
[Installation](installation.md#troubleshooting).

## The Applications icon does nothing, or the browser opens a blank page

The launcher waits up to 10 s for the server to bind port 8080 and shows an
alert if it doesn't. If you see that alert, the server is failing to start:
check the log below, then see [Installation](installation.md#troubleshooting).

## Imports into Desktop / Documents / Downloads silently fail

Those folders are gated by macOS privacy protection (TCC), and the background
agent has no window to show the permission prompt on. Import into `~/Pictures`
instead, or grant Full Disk Access to the bundled Python. See
[Installation](installation.md#troubleshooting).

## Logs

Everything is logged to `cinefetch.log` (async, rotating, 5 MB × 4). Check it
for scan/import/thumbnail errors.

- Run from a checkout: the project root, git-ignored.
- Installed as `/Applications/CineFetch.app`: `~/Library/Logs/CineFetch/cinefetch.log`.

`CINEFETCH_LOG_DIR` overrides the location. The filename and that variable's
name both derive from `app.conf`; see
[Application identity](architecture.md#application-identity).
