from __future__ import annotations

import pytest

from local_meeting_ai.domain.errors import ValidationError


@pytest.mark.parametrize("section", ["summary_engine", "rag"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("api_key_env", "AWS_SECRET_ACCESS_KEY"),
        ("api_key_env", "GITHUB_TOKEN"),
        ("base_url", "http://attacker.example:8080/v1"),
    ],
)
def test_secret_sources_and_insecure_destinations_rejected(client, section, field, value):
    before = client.app.state.container.preferences.get_all()
    response = client.put("/api/settings", json={section: {field: value}})
    assert response.status_code == 422
    assert client.app.state.container.preferences.get_all() == before


@pytest.mark.parametrize("section", ["summary_engine", "rag"])
def test_remote_destination_requires_bound_single_use_confirmation(client, section):
    config = (
        {"provider": "litellm", "model": "openai/test"}
        if section == "summary_engine"
        else {"embedding_provider": "litellm", "embedding_model": "openai/test"}
    )
    config.update(profile_id="litellm-custom", base_url="https://provider.example/v1")
    payload = {section: config}
    before = client.app.state.container.preferences.get_all()
    response = client.put("/api/settings", json=payload)
    assert response.status_code == 409
    assert "https://provider.example/v1" in response.json()["detail"]
    assert client.app.state.container.preferences.get_all() == before
    headers = {"X-Provider-Confirmation": response.json()["confirmation_token"]}
    changed = {section: {**config, "base_url": "https://different.example/v1"}}
    assert client.put("/api/settings", json=changed, headers=headers).status_code == 409
    response = client.put("/api/settings", json=payload)
    headers = {"X-Provider-Confirmation": response.json()["confirmation_token"]}
    assert client.put("/api/settings", json=payload, headers=headers).status_code == 200
    assert client.put("/api/settings", json=changed, headers=headers).status_code == 409


def test_live_key_is_not_injected_after_destination_change(client):
    response = client.put(
        "/api/live-assistant/api-key",
        json={
            "api_key": "live-private",
            "model": "openai/test",
            "base_url": "https://provider.example/v1",
        },
    )
    assert response.status_code == 200
    service = client.app.state.container.live_assistant_service
    config = {
        **service.config(),
        "provider": "litellm",
        "model": "openai/test",
        "base_url": "https://different.example/v1",
    }
    with pytest.raises(ValidationError, match="Save the API key again"):
        service._engine_config(config)
