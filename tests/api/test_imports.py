from __future__ import annotations

import io
import time
import wave
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from local_meeting_ai.domain.errors import CapabilityUnavailableError, ValidationError


def _tiny_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 1600)
    return buffer.getvalue()


def _create_meeting(client: TestClient) -> dict[str, object]:
    response = client.post("/api/meetings", json={"title": "Imported interview"})
    assert response.status_code == 201
    return response.json()


def test_import_streams_to_private_storage_and_creates_job(client: TestClient) -> None:
    meeting = _create_meeting(client)
    response = client.post(
        f"/api/meetings/{meeting['id']}/import",
        files={"file": ("interview.wav", _tiny_wav(), "audio/wav")},
    )
    assert response.status_code == 202
    payload = response.json()
    assert payload["recording"]["original_filename"] == "interview.wav"
    assert payload["recording"]["sha256"]
    assert "local_path" not in payload["recording"]
    assert payload["job"]["job_type"] == "import_media"

    terminal = None
    for _ in range(100):
        current = client.get(f"/api/jobs/{payload['job']['uuid']}").json()
        if current["status"] in {"completed", "failed", "cancelled"}:
            terminal = current
            break
        time.sleep(0.02)
    assert terminal is not None
    assert terminal["status"] in {"completed", "failed"}

    recordings = client.get(f"/api/meetings/{meeting['id']}/recordings")
    assert recordings.status_code == 200
    if terminal["status"] == "completed":
        assert len(recordings.json()) == 1
        assert recordings.json()[0]["duration_ms"] == 100
        assert recordings.json()[0]["channels"] == 1


def test_import_rejects_unsupported_and_empty_files(client: TestClient) -> None:
    meeting = _create_meeting(client)
    unsupported = client.post(
        f"/api/meetings/{meeting['id']}/import",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert unsupported.status_code == 422
    assert "Unsupported media type" in unsupported.json()["detail"]

    empty = client.post(
        f"/api/meetings/{meeting['id']}/import",
        files={"file": ("empty.wav", b"", "audio/wav")},
    )
    assert empty.status_code == 422
    assert empty.json()["detail"] == "The uploaded file is empty"


HOSTILE_TYPES = ["text/html", "text/javascript", "image/svg+xml", "application/xhtml+xml"]


@pytest.mark.parametrize("content_type", HOSTILE_TYPES)
def test_import_ignores_client_content_type(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, content_type: str
) -> None:
    container = client.app.state.container
    # Keep the uploaded bytes available while the import is pending.
    monkeypatch.setattr(container.import_service.queue, "submit", AsyncMock())
    meeting = _create_meeting(client)
    response = client.post(
        f"/api/meetings/{meeting['id']}/import",
        files={"file": ("untrusted.mp4", b"<html>untrusted</html>", content_type)},
    )
    assert response.status_code == 202
    recording = response.json()["recording"]
    assert recording["media_type"] == "video/mp4"
    media = client.get(f"/api/recordings/{recording['id']}/media")
    assert media.status_code == 200
    assert media.headers["content-type"] == "video/mp4"
    assert media.headers["x-content-type-options"] == "nosniff"
    assert media.headers["content-security-policy"] == "default-src 'none'; sandbox"


@pytest.mark.parametrize("content_type", HOSTILE_TYPES)
@pytest.mark.parametrize(
    ("extension", "expected_type", "disposition"),
    [
        (".MP4", "video/mp4", "inline"),
        (".html", "application/octet-stream", "attachment"),
        (".wav", "audio/wav", "inline"),
    ],
)
def test_legacy_recordings_use_safe_headers(
    client: TestClient,
    content_type: str,
    extension: str,
    expected_type: str,
    disposition: str,
) -> None:
    container = client.app.state.container
    meeting = _create_meeting(client)
    path = container.storage.ensure_meeting(meeting["uuid"]) / "original" / f"old{extension}"
    payload = b"<html>legacy untrusted content</html>"
    path.write_bytes(payload)
    recording = container.recordings.create(
        meeting_id=meeting["id"],
        role="original",
        local_path=str(path),
        original_filename="misleading.html",
        media_type=content_type,
        size_bytes=len(payload),
        sha256="legacy",
    )
    url = f"/api/recordings/{recording.id}/media"
    for headers, status in [({}, 200), ({"Range": "bytes=0-3"}, 206)]:
        response = client.get(url, headers=headers)
        assert response.status_code == status
        assert response.headers["content-type"] == expected_type
        assert response.headers["content-disposition"].startswith(disposition + ";")
        assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.content == (payload if status == 200 else payload[:4])


@pytest.mark.parametrize("invalid_media", [True, False])
def test_import_probe_failure_cleanup(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, invalid_media: bool
) -> None:
    container = client.app.state.container
    error = (
        ValidationError("Invalid media")
        if invalid_media
        else CapabilityUnavailableError("FFprobe unavailable")
    )
    monkeypatch.setattr(
        container.import_service.media_probe, "probe_media", AsyncMock(side_effect=error)
    )
    meeting = _create_meeting(client)
    response = client.post(
        f"/api/meetings/{meeting['id']}/import",
        files={"file": ("invalid.mp4", b"untrusted content", "text/html")},
    )
    assert response.status_code == 202
    payload = response.json()
    for _ in range(100):
        job = client.get(f"/api/jobs/{payload['job']['uuid']}").json()
        if job["status"] == "failed":
            break
        time.sleep(0.02)
    assert job["status"] == "failed"
    recordings = container.recordings.list_for_meeting(meeting["id"])
    original = container.storage.meeting_root(meeting["uuid"]) / "original"
    if invalid_media:
        assert recordings == []
        assert list(original.iterdir()) == []
        assert client.get(f"/api/recordings/{payload['recording']['id']}/media").status_code == 404
    else:
        assert len(recordings) == 1
        assert Path(recordings[0].local_path).is_file()
