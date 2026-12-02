# iPhone Transfer (AFC)

How CineFetch reads an iPhone, and the one thing you should know about speed.

## How it works

iPhones don't mount as filesystem volumes. CineFetch talks to them over **AFC (Apple File Conduit)** via [pymobiledevice3](https://github.com/doronz88/pymobiledevice3), the same `usbmux` channel `libimobiledevice` uses.

- **Detection**: `list_ios_devices()` (in `app/ios_device.py`) enumerates USB devices; each appears in the volume dropdown as *"iPhone … (iOS)"*.
- **Paths**: device files use a virtual scheme `afc://<udid>/DCIM/<folder>/<file>` so the rest of the app can treat them like any other path.
- **Scanning**: `/DCIM/` subfolders are listed concurrently, newest folder first, so recent photos appear within ~1–2s even on an 8,000-file library.
- **Connection pool**: `app/afc_pool.py` keeps a pool of reusable AFC connections (`POOL_SIZE`, default 8) so we don't pay the connection handshake per file.
- **Chunked reads**: reads use the AFC `fopen`/`fread`/`fclose` opcodes, plus a manual `FILE_SEEK` (not exposed by pymobiledevice3) for tail reads.

The device must be **unlocked and trusted** ("Trust This Computer") for AFC to work.

## The speed ceiling: ~40 MB/s

Measured on an iPhone 17 Pro over USB-C: pure device read tops out at **~40 MB/s regardless of parallelism** (tested 1–16 concurrent connections) or chunk size.

This is **not** the cable or our code; it's the AFC/usbmux transport. AFC runs over the USB 2.0 interface that `usbmuxd` multiplexes, *even on a USB-C / USB 3 cable*. iOS does not expose AFC over the USB 3 SuperSpeed data path. So ~40 MB/s is a protocol limit.

What that means for import time:

| Selection size | Approx. time @ 40 MB/s |
|---|---|
| 10 GB | ~4 min |
| 50 GB | ~21 min |
| 100 GB | ~42 min |

Bounded, and "not hours" unless the selection is enormous. SD/CF cards have no such limit; they copy at the card reader's full speed.

## Going faster (not implemented)

The only way past the AFC ceiling is a different transport: **PTP / ImageCaptureCore**, the framework macOS Image Capture uses, which *does* use USB 3 (hundreds of MB/s). It would be a hybrid: ImageCaptureCore for iPhone, filesystem for SD/CF. This is a significant re-architecture and is not currently implemented. Notes:

- The transfer speed comes from Apple's framework, so calling it from Python (via `pyobjc`) is as fast as a native Swift app; the language doesn't change throughput.
- A small Swift helper CLI invoked by the Python backend is the lowest-risk way to add it without abandoning the web-app architecture.
