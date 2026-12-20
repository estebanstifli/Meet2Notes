from __future__ import annotations

from unittest.mock import Mock

import pytest


def test_inspect_does_not_create_directories(client, tmp_path):
    target = tmp_path / "not-created" / "deep"
    response = client.post(
        "/api/settings/models-directory/inspect", json={"models_directory": str(target)}
    )
    assert response.status_code == 200
    assert response.json()["existing_entry_count"] == 0
    assert not target.parent.exists()


def test_data_move_requires_confirmation_before_any_filesystem_change(
    client, tmp_path, monkeypatch
):
    schedule = Mock()
    monkeypatch.setattr("local_meeting_ai.api.routes.schedule_data_directory_move", schedule)
    target = tmp_path / "private-data"
    payload = {"models_directory": str(target)}
    response = client.post("/api/settings/data-directory/schedule", json=payload)
    assert response.status_code == 409
    assert str(target) in response.json()["detail"]
    assert not target.exists()
    schedule.assert_not_called()
    headers = {"X-Provider-Confirmation": response.json()["confirmation_token"]}
    assert (
        client.post(
            "/api/settings/data-directory/schedule", json=payload, headers=headers
        ).status_code
        == 200
    )
    schedule.assert_called_once()


@pytest.mark.parametrize(
    "endpoint", ["/api/settings/data-directory/schedule", "/api/settings/models-directory/inspect"]
)
def test_relative_paths_are_rejected(client, endpoint):
    assert client.post(endpoint, json={"models_directory": "relative/path"}).status_code == 422


def test_storage_cannot_overwrite_application_code(client):
    from local_meeting_ai.paths import installation_directory

    target = installation_directory() / "src" / "local_meeting_ai"
    response = client.put("/api/settings", json={"models_directory": str(target)})
    assert response.status_code == 422


def test_confirmation_cannot_be_reused_for_another_path(client, tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    response = client.put("/api/settings", json={"models_directory": str(first)})
    assert response.status_code == 409
    changed = client.put(
        "/api/settings",
        json={"models_directory": str(second)},
        headers={"X-Provider-Confirmation": response.json()["confirmation_token"]},
    )
    assert changed.status_code == 409
    assert not first.exists() and not second.exists()


def test_storage_tree_rejects_external_links_before_copy(tmp_path):
    from local_meeting_ai.api.routes import _validate_storage_tree
    from local_meeting_ai.domain.errors import ValidationError

    root = tmp_path / "models"
    root.mkdir()
    outside = tmp_path / "private"
    outside.mkdir()
    try:
        (root / "escape").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating symlinks requires OS permissions")
    with pytest.raises(ValidationError):
        _validate_storage_tree(root)


def test_existing_storage_location_is_grandfathered(tmp_path, monkeypatch):
    from local_meeting_ai.api import routes

    installation = tmp_path / "application"
    existing = installation / "legacy-custom-models"
    existing.mkdir(parents=True)
    monkeypatch.setattr(routes, "installation_directory", lambda: installation)
    assert routes._validate_models_directory(str(existing), existing=existing) == str(existing)
