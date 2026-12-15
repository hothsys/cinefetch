"""Unit tests for filename computation and collision handling in the importer."""

import asyncio
import os
from datetime import datetime

from app.importer import _resolve_collision, compute_filename, run_import_job
from app.models import ImportRequest

OVERRIDE = datetime(2026, 3, 5, 14, 30, 0)


class TestComputeFilename:
    def test_no_pattern_returns_basename(self):
        assert compute_filename("/sd/DCIM/IMG_1234.JPG", None, None, None, 1, 1) == "IMG_1234.JPG"

    def test_original_token(self):
        name = compute_filename("/sd/IMG_1234.JPG", "{original}", None, None, 1, 1)
        assert name == "IMG_1234.JPG"

    def test_prefix_token(self):
        name = compute_filename("/sd/IMG_1234.JPG", "{prefix}-{original}", "trip", None, 1, 1)
        assert name == "trip-IMG_1234.JPG"

    def test_empty_prefix_renders_empty(self):
        name = compute_filename("/sd/IMG_1234.JPG", "{prefix}{original}", None, None, 1, 1)
        assert name == "IMG_1234.JPG"

    def test_date_token_with_override(self):
        name = compute_filename(
            "/sd/IMG_1234.JPG", "{date}_{original}", None, None, 1, 1, date_override=OVERRIDE
        )
        assert name == "20260305_IMG_1234.JPG"

    def test_date_format_applies(self):
        name = compute_filename(
            "/sd/IMG_1234.JPG", "{date}", None, "%Y-%m-%d", 1, 1, date_override=OVERRIDE
        )
        assert name == "2026-03-05.JPG"

    def test_datetime_token_with_override(self):
        name = compute_filename(
            "/sd/IMG_1234.JPG", "{datetime}", None, None, 1, 1, date_override=OVERRIDE
        )
        assert name == "20260305_143000.JPG"

    def test_counter_padding(self):
        name = compute_filename(
            "/sd/IMG_1234.JPG", "{counter}", None, None, 7, 4, date_override=OVERRIDE
        )
        assert name == "0007.JPG"

    def test_date_tokens_fall_back_without_source_file(self):
        # The file does not exist, so EXIF and mtime both fail and the date
        # falls back to now(). The shape is what matters, not the value.
        name = compute_filename("/nonexistent/x.jpg", "{date}_{counter}", None, None, 3, 2)
        head, counter = name.removesuffix(".jpg").rsplit("_", 1)
        assert len(head) == 8 and head.isdigit()
        assert counter == "03"

    def test_afc_path_with_date_needs_no_file(self):
        name = compute_filename("afc://DCIM/IMG_1.JPG", "{date}_{counter}", None, None, 1, 1)
        head, _ = name.removesuffix(".JPG").rsplit("_", 1)
        assert len(head) == 8 and head.isdigit()

    def test_forward_slashes_flattened(self):
        name = compute_filename("/sd/IMG_1.jpg", "sub/{original}", None, None, 1, 1)
        assert name == "sub_IMG_1.jpg"

    def test_backslashes_flattened(self):
        name = compute_filename("/sd/IMG_1.jpg", "a\\b{original}", None, None, 1, 1)
        assert name == "a_bIMG_1.jpg"

    def test_prefix_cannot_escape_output_dir(self):
        name = compute_filename("/sd/IMG_1.jpg", "{prefix}{original}", "../evil", None, 1, 1)
        assert "/" not in name
        assert name == ".._evilIMG_1.jpg"

    def test_extension_preserved_from_source(self):
        name = compute_filename("/sd/clip.MOV", "{date}", None, None, 1, 1, date_override=OVERRIDE)
        assert name == "20260305.MOV"


class TestResolveCollision:
    def test_free_name_returned_as_is(self, tmp_path):
        assert _resolve_collision(str(tmp_path), "a.jpg", set()) == "a.jpg"

    def test_existing_file_gets_suffix(self, tmp_path):
        (tmp_path / "a.jpg").write_bytes(b"x")
        assert _resolve_collision(str(tmp_path), "a.jpg", set()) == "a_1.jpg"

    def test_reserved_name_gets_suffix(self, tmp_path):
        assert _resolve_collision(str(tmp_path), "a.jpg", {"a.jpg"}) == "a_1.jpg"

    def test_increments_past_taken_suffixes(self, tmp_path):
        (tmp_path / "a.jpg").write_bytes(b"x")
        (tmp_path / "a_1.jpg").write_bytes(b"x")
        assert _resolve_collision(str(tmp_path), "a.jpg", set()) == "a_2.jpg"

    def test_disk_and_reserved_combine(self, tmp_path):
        (tmp_path / "a.jpg").write_bytes(b"x")
        assert _resolve_collision(str(tmp_path), "a.jpg", {"a_1.jpg"}) == "a_2.jpg"

    def test_suffix_keeps_extension(self, tmp_path):
        (tmp_path / "a.tar.gz").write_bytes(b"x")
        result = _resolve_collision(str(tmp_path), "a.tar.gz", set())
        assert result == "a.tar_1.gz"

    def test_collision_checks_output_dir(self, tmp_path):
        # A file with the same name elsewhere must not trigger a suffix.
        other = tmp_path / "elsewhere"
        other.mkdir()
        (other / "a.jpg").write_bytes(b"x")
        assert _resolve_collision(os.path.join(str(tmp_path), "out"), "a.jpg", set()) == "a.jpg"


class TestRunImportJob:
    def _run(self, request):
        async def go():
            queue = asyncio.Queue()
            await run_import_job(request, queue, asyncio.Event())
            items = []
            while not queue.empty():
                items.append(queue.get_nowait())
            return items

        return asyncio.run(go())

    def test_failure_before_first_progress_queues_an_error(self, tmp_path):
        blocker = tmp_path / "file"
        blocker.write_text("x")
        request = ImportRequest(files=["/sd/a.jpg"], output_dir=str(blocker / "out"))
        items = self._run(request)
        assert len(items) == 1
        assert items[0].status == "error"
        assert items[0].total == 1
        assert items[0].errors[0]["error"]

    def test_successful_import_ends_with_completed(self, tmp_path):
        src = tmp_path / "a.jpg"
        src.write_bytes(b"data")
        out = tmp_path / "out"
        items = self._run(ImportRequest(files=[str(src)], output_dir=str(out)))
        assert items[-1].status == "completed"
        assert (out / "a.jpg").read_bytes() == b"data"


class TestSidecars:
    def _run(self, request):
        async def go():
            queue = asyncio.Queue()
            await run_import_job(request, queue, asyncio.Event())
            items = []
            while not queue.empty():
                items.append(queue.get_nowait())
            return items

        return asyncio.run(go())

    def test_sidecars_travel_with_their_media(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_1.MOV").write_bytes(b"mov")
        (src / "IMG_1.AAE").write_bytes(b"aae")
        (src / "IMG_1.THM").write_bytes(b"thm")
        (src / "IMG_1.XMP").write_bytes(b"xmp")
        (src / "IMG_2.AAE").write_bytes(b"other")
        out = tmp_path / "out"
        items = self._run(ImportRequest(files=[str(src / "IMG_1.MOV")], output_dir=str(out)))
        assert items[-1].status == "completed"
        assert sorted(p.name for p in out.iterdir()) == [
            "IMG_1.AAE",
            "IMG_1.MOV",
            "IMG_1.THM",
            "IMG_1.XMP",
        ]
        assert (out / "IMG_1.AAE").read_bytes() == b"aae"

    def test_sidecar_follows_the_renamed_media(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_1.MOV").write_bytes(b"mov")
        (src / "IMG_1.AAE").write_bytes(b"aae")
        out = tmp_path / "out"
        request = ImportRequest(
            files=[str(src / "IMG_1.MOV")],
            output_dir=str(out),
            rename_pattern="{prefix}{counter}",
            prefix="trip_",
            counter_start=7,
            counter_padding=3,
        )
        self._run(request)
        assert sorted(p.name for p in out.iterdir()) == ["trip_007.AAE", "trip_007.MOV"]

    def test_edited_photo_gets_the_original_numbers_sidecar(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_E5.JPG").write_bytes(b"jpg")
        (src / "IMG_5.AAE").write_bytes(b"aae")
        out = tmp_path / "out"
        self._run(ImportRequest(files=[str(src / "IMG_E5.JPG")], output_dir=str(out)))
        assert sorted(p.name for p in out.iterdir()) == ["IMG_E5.AAE", "IMG_E5.JPG"]

    def test_media_without_sidecars_imports_alone(self, tmp_path):
        src = tmp_path / "a.jpg"
        src.write_bytes(b"data")
        out = tmp_path / "out"
        items = self._run(ImportRequest(files=[str(src)], output_dir=str(out)))
        assert items[-1].status == "completed"
        assert [p.name for p in out.iterdir()] == ["a.jpg"]

    def test_orphan_sidecar_is_not_overwritten_and_pair_moves_together(self, tmp_path):
        # An existing sidecar with no matching media: the media name looks
        # free, but importing onto that stem would overwrite the sidecar.
        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_1.JPG").write_bytes(b"new-jpg")
        (src / "IMG_1.XMP").write_bytes(b"new-xmp")
        out = tmp_path / "out"
        out.mkdir()
        (out / "IMG_1.XMP").write_bytes(b"existing-xmp")
        items = self._run(ImportRequest(files=[str(src / "IMG_1.JPG")], output_dir=str(out)))
        assert items[-1].status == "completed"
        assert (out / "IMG_1.XMP").read_bytes() == b"existing-xmp"
        assert not (out / "IMG_1.JPG").exists()
        assert (out / "IMG_1_1.JPG").read_bytes() == b"new-jpg"
        assert (out / "IMG_1_1.XMP").read_bytes() == b"new-xmp"

    def test_existing_media_and_sidecar_unchanged_pair_suffixes_together(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_1.JPG").write_bytes(b"new-jpg")
        (src / "IMG_1.XMP").write_bytes(b"new-xmp")
        out = tmp_path / "out"
        out.mkdir()
        (out / "IMG_1.JPG").write_bytes(b"existing-jpg")
        (out / "IMG_1.XMP").write_bytes(b"existing-xmp")
        (out / "IMG_1_1.XMP").write_bytes(b"orphan-xmp")
        items = self._run(ImportRequest(files=[str(src / "IMG_1.JPG")], output_dir=str(out)))
        assert items[-1].status == "completed"
        assert (out / "IMG_1.JPG").read_bytes() == b"existing-jpg"
        assert (out / "IMG_1.XMP").read_bytes() == b"existing-xmp"
        assert (out / "IMG_1_1.XMP").read_bytes() == b"orphan-xmp"
        # _1 is blocked by the orphan sidecar alone, so the pair lands on _2.
        assert (out / "IMG_1_2.JPG").read_bytes() == b"new-jpg"
        assert (out / "IMG_1_2.XMP").read_bytes() == b"new-xmp"

    def test_two_media_sharing_a_stem_keep_matching_sidecar_stems(self, tmp_path):
        # IMG_1.JPG and IMG_1.HEIC are distinct media names but share the
        # stem, so both sidecars would land on IMG_1.XMP without a unit
        # reservation. Each media must end up with a sidecar on its own stem.
        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_1.JPG").write_bytes(b"jpg")
        (src / "IMG_1.HEIC").write_bytes(b"heic")
        (src / "IMG_1.XMP").write_bytes(b"xmp")
        out = tmp_path / "out"
        items = self._run(
            ImportRequest(
                files=[str(src / "IMG_1.JPG"), str(src / "IMG_1.HEIC")],
                output_dir=str(out),
            )
        )
        assert items[-1].status == "completed"
        names = sorted(p.name for p in out.iterdir())
        assert len(names) == 4
        media_stems = {os.path.splitext(n)[0] for n in names if not n.endswith(".XMP")}
        sidecar_stems = {os.path.splitext(n)[0] for n in names if n.endswith(".XMP")}
        assert media_stems == {"IMG_1", "IMG_1_1"}
        assert sidecar_stems == media_stems
        for stem in sidecar_stems:
            assert (out / f"{stem}.XMP").read_bytes() == b"xmp"

    def test_edited_and_original_each_get_the_shared_sidecar(self, tmp_path):
        # _find_sidecars pairs IMG_5.AAE with both IMG_5.JPG and the edited
        # IMG_E5.JPG. Both imports keep a copy on their own stem; neither
        # overwrites the other.
        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_5.JPG").write_bytes(b"original")
        (src / "IMG_E5.JPG").write_bytes(b"edited")
        (src / "IMG_5.AAE").write_bytes(b"aae")
        out = tmp_path / "out"
        items = self._run(
            ImportRequest(
                files=[str(src / "IMG_5.JPG"), str(src / "IMG_E5.JPG")],
                output_dir=str(out),
            )
        )
        assert items[-1].status == "completed"
        assert sorted(p.name for p in out.iterdir()) == [
            "IMG_5.AAE",
            "IMG_5.JPG",
            "IMG_E5.AAE",
            "IMG_E5.JPG",
        ]
        assert (out / "IMG_5.AAE").read_bytes() == b"aae"
        assert (out / "IMG_E5.AAE").read_bytes() == b"aae"

    def test_phone_sidecars_are_found_and_copied(self, tmp_path, monkeypatch):
        from app import importer

        class FakeAfc:
            async def listdir(self, folder):
                assert folder == "/DCIM/100APPLE/"
                return ["IMG_9.MOV", "IMG_9.AAE", "IMG_8.AAE"]

        class FakePooled:
            def __init__(self, udid, label=""):
                pass

            async def __aenter__(self):
                return FakeAfc()

            async def __aexit__(self, *exc):
                return False

        copied = []

        async def fake_copy_ios_file(path, dest):
            copied.append(path)
            with open(dest, "wb") as f:
                f.write(b"x")

        monkeypatch.setattr("app.afc_pool.pooled_afc", FakePooled)
        monkeypatch.setattr("app.ios_device.copy_ios_file", fake_copy_ios_file)
        found = asyncio.run(importer._find_sidecars("afc://udid-1/DCIM/100APPLE/IMG_9.MOV"))
        assert found == ["afc://udid-1/DCIM/100APPLE/IMG_9.AAE"]
        out = tmp_path / "out"
        items = self._run(
            ImportRequest(files=["afc://udid-1/DCIM/100APPLE/IMG_9.MOV"], output_dir=str(out))
        )
        assert items[-1].status == "completed"
        assert sorted(p.name for p in out.iterdir()) == ["IMG_9.AAE", "IMG_9.MOV"]


class TestImportSummary:
    def _run(self, request):
        async def go():
            queue = asyncio.Queue()
            await run_import_job(request, queue, asyncio.Event())
            items = []
            while not queue.empty():
                items.append(queue.get_nowait())
            return items

        return asyncio.run(go())

    def test_one_failed_media_copy_reports_one_success(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        (src / "good.jpg").write_bytes(b"data")
        out = tmp_path / "out"
        items = self._run(
            ImportRequest(
                files=[str(src / "good.jpg"), str(src / "missing.jpg")],
                output_dir=str(out),
            )
        )
        final = items[-1]
        assert final.status == "completed_with_errors"
        assert final.succeeded == 1
        assert final.completed == 2
        assert final.succeeded + len(final.errors) == final.completed
        assert final.errors[0]["kind"] == "media"
        assert final.errors[0]["file"] == "missing.jpg"
        assert str(src) not in final.errors[0]["error"]

    def test_companion_failure_is_a_warning_not_a_failed_copy(self, tmp_path, monkeypatch):
        from app import importer

        src = tmp_path / "src"
        src.mkdir()
        (src / "IMG_1.MOV").write_bytes(b"mov")
        (src / "IMG_1.AAE").write_bytes(b"aae")
        real_copy = importer._copy_one

        async def flaky_copy(source, dest):
            if source.endswith(".AAE"):
                return "Permission denied"
            return await real_copy(source, dest)

        monkeypatch.setattr(importer, "_copy_one", flaky_copy)
        out = tmp_path / "out"
        items = self._run(ImportRequest(files=[str(src / "IMG_1.MOV")], output_dir=str(out)))
        final = items[-1]
        assert final.status == "completed_with_warnings"
        assert final.succeeded == 1
        assert final.errors == [
            {"file": "IMG_1.AAE", "error": "Permission denied", "kind": "companion"}
        ]
        assert (out / "IMG_1.MOV").read_bytes() == b"mov"

    def test_failed_copy_in_folder_with_spaces_shows_no_path(self, tmp_path):
        src = tmp_path / "My Photos" / "2026 Trip"
        src.mkdir(parents=True)
        out = tmp_path / "out"
        items = self._run(ImportRequest(files=[str(src / "missing.jpg")], output_dir=str(out)))
        final = items[-1]
        assert final.status == "completed_with_errors"
        assert final.errors == [
            {"file": "missing.jpg", "error": "No such file or directory", "kind": "media"}
        ]
        assert "My Photos" not in str(final.errors)
        assert str(tmp_path) not in str(final.errors)

    def test_import_level_failure_is_not_a_failed_file_row(self, tmp_path):
        blocker = tmp_path / "not a folder"
        blocker.write_bytes(b"x")
        items = self._run(ImportRequest(files=[str(tmp_path / "a.jpg")], output_dir=str(blocker)))
        final = items[-1]
        assert final.status == "error"
        assert len(final.errors) == 1
        assert final.errors[0]["kind"] == "import"
        assert final.errors[0]["file"] == ""
        assert str(tmp_path) not in str(final.errors)
