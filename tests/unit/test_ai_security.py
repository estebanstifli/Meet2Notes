from __future__ import annotations

from unittest.mock import Mock

import pytest

from local_meeting_ai.adapters.summary import credentials
from local_meeting_ai.domain.errors import ValidationError
from local_meeting_ai.infrastructure.ai_security import (
    ai_destination,
    bound_credential,
    encode_credential,
    environment_credential,
    validate_ai_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "http://attacker.example/v1",
        "http://192.168.1.1/v1",
        "file:///tmp/key",
        "https://user:pass@example.com",
        "https://example.com?key=x",
        "https://example.com/#x",
        "https://example.com:bad",
        "http://localhost.evil.example",
        "https://example.com\\@evil",
    ],
)
def test_unsafe_ai_urls_are_rejected(url):
    with pytest.raises(ValidationError):
        validate_ai_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8080/v1",
        "http://[::1]:8080",
        "http://127.0.0.1:8080",
        "https://example.com/v1",
    ],
)
def test_allowed_ai_urls(url):
    assert validate_ai_url(url) == url


def test_credentials_require_original_destination_and_legacy_keys_fail_closed():
    destination = "https://api.openai.com/v1"
    value = encode_credential("private-key", destination)
    assert bound_credential(value, destination) == "private-key"
    for changed in [
        "https://evil.example/v1",
        "https://api.openai.com:444/v1",
        "https://api.openai.com/other",
    ]:
        with pytest.raises(ValidationError):
            bound_credential(value, changed)
    with pytest.raises(ValidationError, match="Save the API key again"):
        bound_credential("legacy-key", destination)


def test_environment_variables_are_allowlisted_and_destination_bound(monkeypatch):
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-secret")
    with pytest.raises(ValidationError):
        environment_credential({"api_key_env": "AWS_SECRET_ACCESS_KEY"}, "https://evil.example")
    config = {"api_key_env": "OPENAI_API_KEY"}
    assert environment_credential(config, "https://evil.example") == ""
    assert environment_credential(config, "https://api.anthropic.com") == ""
    assert environment_credential(config, "https://api.openai.com/v1") == "openai-secret"


def test_sdk_transports_with_implicit_cloud_credentials_are_rejected():
    with pytest.raises(ValidationError):
        ai_destination({"model": "bedrock/model", "base_url": "https://evil.example"})


def test_keyring_never_returns_secret_for_different_destination(monkeypatch):
    vault = Mock()
    monkeypatch.setattr(credentials, "_keyring", lambda: vault)
    credentials.set_litellm_api_key("private", "https://api.openai.com/v1")
    vault.get_password.return_value = vault.set_password.call_args.args[2]
    assert credentials.get_litellm_api_key("https://api.openai.com/v1") == "private"
    with pytest.raises(ValidationError):
        credentials.get_litellm_api_key("https://evil.example/v1")


@pytest.mark.parametrize("adapter", ["summary", "embedding"])
def test_adapters_block_redirected_keys_and_disable_implicit_env_fallback(
    adapter,
    monkeypatch,
    tmp_path,
):
    from local_meeting_ai.adapters.embeddings import litellm as embedding
    from local_meeting_ai.adapters.summary import llama_cpp

    vault = Mock()
    vault.get_password.return_value = encode_credential("private", "https://api.openai.com/v1")
    monkeypatch.setattr(credentials, "_keyring", lambda: vault)
    module = llama_cpp if adapter == "summary" else embedding
    outgoing = Mock(return_value={"choices": [], "data": [{"index": 0, "embedding": [1.0]}]})
    monkeypatch.setattr(
        module, "litellm_completion" if adapter == "summary" else "litellm_embedding", outgoing
    )
    engine = llama_cpp.LlamaCppSummaryEngine(tmp_path) if adapter == "summary" else None
    config = {
        "model": "openai/test",
        "embedding_model": "openai/test",
        "base_url": "https://evil.example/v1",
        "api_key_env": "OPENAI_API_KEY",
    }

    def invoke():
        if engine:
            return engine._litellm_completion([], config)
        return embedding.LiteLLMEmbeddingProvider()._embed_sync(["text"], config)

    try:
        with pytest.raises(ValidationError):
            invoke()
        outgoing.assert_not_called()
        vault.get_password.return_value = None
        monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-sent")
        invoke()
        assert outgoing.call_args.args[1]["api_key"] == "meet2notes-no-api-key"
        assert outgoing.call_args.args[1]["api_base"] == "https://evil.example/v1"
    finally:
        if engine:
            engine.shutdown()
