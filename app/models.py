from pydantic import BaseModel

RAW_EXTENSIONS = {".arw", ".nef", ".cr2", ".cr3", ".dng", ".raf", ".orf", ".rw2"}
STANDARD_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tiff", ".tif"}
VIDEO_EXTENSIONS = {".mov", ".mp4", ".mts", ".avi"}
ALL_EXTENSIONS = RAW_EXTENSIONS | STANDARD_EXTENSIONS | VIDEO_EXTENSIONS


def classify_file_type(extension: str) -> str | None:
    ext = extension.lower()
    if ext in RAW_EXTENSIONS:
        return "raw"
    if ext in STANDARD_EXTENSIONS:
        return "standard"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    return None


class VolumeInfo(BaseModel):
    name: str
    path: str
    size_bytes: int | None = None
    free_bytes: int | None = None


class FileEntry(BaseModel):
    path: str
    filename: str
    extension: str
    size_bytes: int
    modified_time: float
    file_type: str
    date_taken: str | None = None


class ImportRequest(BaseModel):
    files: list[str]
    output_dir: str
    rename_pattern: str | None = None
    prefix: str | None = None
    date_format: str | None = None
    counter_start: int = 1
    counter_padding: int = 4


class ImportProgress(BaseModel):
    total: int
    completed: int
    succeeded: int = 0
    current_file: str = ""
    errors: list[dict] = []
    status: str = "running"
