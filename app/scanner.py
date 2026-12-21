import asyncio
import os
from collections.abc import AsyncGenerator

from app.models import ALL_EXTENSIONS, FileEntry, classify_file_type

# Windows trash folders are not dot-prefixed; macOS's .Trashes and
# AppleDouble files are covered by the hidden-name check.
_TRASH_DIRS = {"$recycle.bin", "recycler", "recycled"}


async def scan_volume(volume_path: str) -> AsyncGenerator[list[FileEntry], None]:
    batch_size = 50

    def _walk():
        results = []
        for root, dirs, files in os.walk(volume_path):
            # Prune hidden and trash folders before walking into them. Keep
            # scan order stable for the visible entries.
            dirs[:] = sorted(
                name
                for name in dirs
                if not name.startswith(".") and name.casefold() not in _TRASH_DIRS
            )
            for filename in sorted(files):
                if filename.startswith("."):
                    continue
                ext = os.path.splitext(filename)[1].lower()
                if ext not in ALL_EXTENSIONS:
                    continue
                full_path = os.path.join(root, filename)
                try:
                    st = os.stat(full_path)
                except OSError:
                    continue
                file_type = classify_file_type(ext)
                if file_type is None:
                    continue
                results.append(
                    FileEntry(
                        path=full_path,
                        filename=filename,
                        extension=ext,
                        size_bytes=st.st_size,
                        modified_time=st.st_mtime,
                        file_type=file_type,
                    )
                )
        return results

    all_files = await asyncio.to_thread(_walk)
    for i in range(0, len(all_files), batch_size):
        yield all_files[i : i + batch_size]
