from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "null"},
    ],
)
def test_cross_origin_requests_have_no_side_effects(client: TestClient, headers: dict) -> None:
    requested = []
    client.app.state.request_shutdown = lambda: requested.append(True)
    response = client.post("/api/application/shutdown", headers=headers)
    assert response.status_code == 403
    assert response.headers["x-content-type-options"] == "nosniff"
    assert not requested
    assert not client.app.state.shutdown_requested

    meeting = client.post("/api/meetings", json={"title": "Protected"}).json()
    response = client.post(
        f"/api/meetings/{meeting['id']}/import",
        headers=headers,
        files={"file": ("payload.mp4", b"untrusted content", "text/html")},
    )
    assert response.status_code == 403
    container = client.app.state.container
    assert not container.recordings.list_for_meeting(meeting["id"])
    assert not list(container.storage.meeting_root(meeting["uuid"]).rglob("*.mp4"))

    response = client.post("/api/meetings", headers=headers, content=b'{"title":"Blocked"}')
    assert response.status_code == 403
    assert container.meetings.count() == 1


@pytest.mark.parametrize("origin", ["http://localhost:8765", "http://127.0.0.1:8765"])
def test_local_browser_can_import(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    headers = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
    monkeypatch.setattr(client.app.state.container.queue, "submit", AsyncMock())
    meeting = client.post("/api/meetings", headers=headers, json={"title": "Local"})
    assert meeting.status_code == 201
    response = client.post(
        f"/api/meetings/{meeting.json()['id']}/import",
        headers=headers,
        files={"file": ("audio.wav", b"pending validation", "audio/wav")},
    )
    assert response.status_code == 202


def test_json_without_content_type_is_rejected(client: TestClient) -> None:
    response = client.post("/api/meetings", content=b'{"title":"No content type"}')
    assert response.status_code == 422
    assert client.app.state.container.meetings.count() == 0
