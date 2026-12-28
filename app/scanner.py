import asyncio
import os
from collections.abc import AsyncGenerator

from app.models import ALL_EXTENSIONS, FileEntry, classify_file_type

# Windows trash folders are not dot-prefixed; macOS's .Trashes and
# AppleDouble files are covered by the hidden-name check.
_TRASH_DIRS = {"$recycle.bin", "recycler", "recycled"}


async def scan_volume(
    volume_path: str, skipped: dict[str, int] | None = None
) -> AsyncGenerator[list[FileEntry], None]:
    """Yield media in batches. Folders and files that could not be read are
    counted into `skipped`, as are linked folders, which are not followed;
    hidden and trash entries are left out on purpose."""
    batch_size = 50
    skipped = {"folders": 0, "files": 0} if skipped is None else skipped

    def _unreadable_folder(_error):
        skipped["folders"] += 1

    def _walk():
        results = []
        for root, dirs, files in os.walk(volume_path, onerror=_unreadable_folder):
            # Prune hidden and trash folders before walking into them. Keep
            # scan order stable for the visible entries.
            dirs[:] = sorted(
                name
                for name in dirs
                if not name.startswith(".") and name.casefold() not in _TRASH_DIRS
            )
            # os.walk lists a linked folder but does not enter it
            linked = sum(os.path.islink(os.path.join(root, name)) for name in dirs)
            if linked:
                skipped["linked"] = skipped.get("linked", 0) + linked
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
                    skipped["files"] += 1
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
