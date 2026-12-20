"""Explicit destinations and credential selection for outbound AI requests."""

from __future__ import annotations

import ipaddress
import json
import os
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from local_meeting_ai.domain.errors import ValidationError

ApiKeyEnvironment = Literal[
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "MEET2NOTES_AI_API_KEY",
    "MEET2NOTES_LIVE_ASSISTANT_API_KEY",
    "",
]
DEFAULT_ENDPOINTS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com",
    "ollama": "http://127.0.0.1:11434",
    "ollama_chat": "http://127.0.0.1:11434",
}
PROVIDER_VARIABLES = {
    "OPENAI_API_KEY": "openai",
    "ANTHROPIC_API_KEY": "anthropic",
    "GEMINI_API_KEY": "gemini",
}


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_ai_url(value: str) -> str:
    try:
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or any(c.isspace() for c in value)
            or "\\" in value
        ):
            raise ValueError
        if url.scheme == "http" and not is_loopback(url.hostname):
            raise ValueError
        port = url.port
        host = url.hostname
        authority = f"[{host}]" if ":" in host else host
        if port and port != (443 if url.scheme == "https" else 80):
            authority += f":{port}"
        return urlunsplit((url.scheme, authority, url.path.rstrip("/"), "", ""))
    except ValueError as error:
        raise ValidationError(
            "AI destinations require HTTPS (HTTP is allowed only on loopback), "
            "without credentials, query parameters or fragments."
        ) from error


def ai_destination(config: dict[str, Any]) -> str:
    model = str(config.get("embedding_model") or config.get("model") or "")
    provider = model.split("/", 1)[0]
    # These transports take explicit API keys. Other SDKs can implicitly use
    # cloud credentials from the environment, so require a supported transport.
    if provider not in DEFAULT_ENDPOINTS:
        raise ValidationError("Use an openai/, anthropic/, gemini/ or ollama model transport")
    return validate_ai_url(str(config.get("base_url") or DEFAULT_ENDPOINTS[provider]))


def encode_credential(value: str, destination: str) -> str:
    return json.dumps({"key": value, "destination": validate_ai_url(destination)})


def bound_credential(value: str | None, destination: str) -> str | None:
    if not value:
        return None
    try:
        record = json.loads(value)
        key = record.get("key") if isinstance(record, dict) else None
        if (
            isinstance(record, dict)
            and record.get("destination") == destination
            and isinstance(key, str)
        ):
            return key
    except (ValueError, TypeError):
        pass
    raise ValidationError("Save the API key again for this AI destination before sending data")


def environment_credential(config: dict[str, Any], destination: str) -> str:
    name = str(config.get("api_key_env") or "")
    allowed = {
        *PROVIDER_VARIABLES,
        "MEET2NOTES_AI_API_KEY",
        "MEET2NOTES_LIVE_ASSISTANT_API_KEY",
        "",
    }
    if name not in allowed:
        raise ValidationError("Unsupported API key environment variable")
    provider = PROVIDER_VARIABLES.get(name)
    approved = (
        {DEFAULT_ENDPOINTS[provider]}
        if provider
        else {DEFAULT_ENDPOINTS[p] for p in ("openai", "anthropic", "gemini")}
    )
    if destination not in approved:
        # Never inspect environment values for custom destinations.
        return ""
    return os.getenv(name, "") if name else ""
