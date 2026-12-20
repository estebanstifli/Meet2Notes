from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import Request

from local_meeting_ai.domain.errors import ConfirmationRequiredError, ValidationError
from local_meeting_ai.infrastructure.ai_security import ai_destination, is_loopback

logger = logging.getLogger(__name__)


class ProviderConfirmationRequired(ConfirmationRequiredError):
    def __init__(self, token: str, destinations: list[str]) -> None:
        super().__init__("Confirm sending meeting text to: " + ", ".join(destinations))
        self.token = token


def require_confirmation(
    request: Request,
    current: dict[str, Any],
    values: dict[str, Any],
    detail: str,
) -> None:
    signature = (request.url.path, current, values)
    if getattr(request.state, "confirmed_action", None) == signature:
        return
    now = time.monotonic()
    pending = getattr(request.app.state, "provider_confirmations", {})
    pending = {key: item for key, item in pending.items() if item[0] > now}
    token = request.headers.get("x-provider-confirmation", "")
    entry = pending.pop(token, None)
    request.app.state.provider_confirmations = pending
    if entry and entry[1:] == (request.url.path, current, values):
        request.state.confirmed_action = signature
        return
    if len(pending) >= 128:
        pending.pop(next(iter(pending)))
    challenge = uuid4().hex
    pending[challenge] = (now + 300, request.url.path, current, values)
    error = ProviderConfirmationRequired(challenge, [])
    error.args = (detail,)
    raise error


def confirm_provider_changes(
    request: Request,
    current: dict[str, Any],
    values: dict[str, Any],
) -> None:
    changes = []
    for section in ("summary_engine", "rag", "live_assistant"):
        if section not in values:
            continue
        old = current.get(section) or {}
        new = {**old, **values[section]}
        provider_key = "embedding_provider" if section == "rag" else "provider"
        if new.get(provider_key, "local") in {"local", "disabled", "fastembed"}:
            continue
        # Explicit external OpenAI-compatible servers may use bare model names.
        endpoint_config = dict(new)
        if new.get(provider_key) == "openai-compatible":
            endpoint_config["model"] = "openai/" + str(new.get("model", ""))
        destination = ai_destination(endpoint_config)
        try:
            previous = ai_destination(old) if old.get(provider_key) != "local" else None
        except ValidationError:
            previous = None
        if destination != previous or new.get(provider_key) != old.get(provider_key):
            changes.append((section, previous, destination))
    remote = [
        f"{section}: {dest}"
        for section, _, dest in changes
        if not is_loopback(urlsplit(dest).hostname or "")
    ]
    if remote:
        require_confirmation(
            request, current, values, "Confirm sending meeting text to: " + ", ".join(remote)
        )
    for section, previous, destination in changes:
        logger.info("AI destination changed: %s %s -> %s", section, previous, destination)
