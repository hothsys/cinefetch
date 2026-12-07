"""A failed import must end the progress stream with an error, not hang it."""

import json

from fastapi.testclient import TestClient

from app import main


def _events(client, job_id):
    out = []
    with client.stream("GET", f"/api/import/{job_id}/progress") as resp:
        for line in resp.iter_lines():
            if line.startswith("data: "):
                out.append(json.loads(line[6:]))
            if line.startswith("event: done"):
                break
    return out


def test_failure_before_first_progress_ends_stream_with_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    body = {"files": [str(tmp_path / "a.jpg")], "output_dir": str(blocker / "out")}
    with TestClient(main.app) as client:
        job_id = client.post("/api/import", json=body).json()["job_id"]
        events = _events(client, job_id)
    assert events[-1]["status"] == "error"
    assert events[-1]["total"] == 1
    assert events[-1]["errors"][0]["error"]
    assert job_id not in main._import_jobs


def test_successful_import_still_completes(tmp_path):
    src = tmp_path / "a.jpg"
    src.write_bytes(b"data")
    out = tmp_path / "out"
    body = {"files": [str(src)], "output_dir": str(out)}
    with TestClient(main.app) as client:
        job_id = client.post("/api/import", json=body).json()["job_id"]
        events = _events(client, job_id)
    assert events[-1]["status"] == "completed"
    assert (out / "a.jpg").read_bytes() == b"data"
