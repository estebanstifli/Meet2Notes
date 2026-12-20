from __future__ import annotations

import pytest
from starlette.requests import Request

from local_meeting_ai.api.request_security import local_browser_origins, permits_mutation


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({}, True),
        ({"origin": "http://127.0.0.1:8765"}, True),
        ({"origin": "http://localhost:8765"}, True),
        ({"sec-fetch-site": "same-origin"}, True),
        ({"sec-fetch-site": "none"}, True),
        ({"origin": "http://localhost:8765", "sec-fetch-site": "same-origin"}, True),
        ({"origin": "https://evil.example"}, False),
        ({"origin": "https://evil.example", "sec-fetch-site": "same-origin"}, False),
        ({"origin": "null"}, False),
        ({"origin": ""}, False),
        ({"origin": "http://localhost:8766"}, False),
        ({"origin": "https://localhost:8765"}, False),
        ({"origin": "http://localhost:8765.evil.example"}, False),
        ({"origin": "http://localhost:8765/"}, False),
        ({"origin": "http://localhost:8765@evil.example"}, False),
        ({"sec-fetch-site": "cross-site"}, False),
        ({"sec-fetch-site": "same-site"}, False),
        ({"sec-fetch-site": ""}, False),
        ({"sec-fetch-site": "unexpected"}, False),
        ({"origin": "http://localhost:8765", "sec-fetch-site": "cross-site"}, False),
        ({"sec-fetch-mode": "no-cors"}, False),
        ({"sec-fetch-dest": "document"}, False),
        ({"origin": "http://localhost:8765", "sec-fetch-mode": "cors"}, True),
    ],
)
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_mutation_headers(headers: dict[str, str], allowed: bool, method: str) -> None:
    request = Request(
        {
            "type": "http",
            "method": method,
            "headers": [(key.encode(), value.encode()) for key, value in headers.items()],
        }
    )
    assert permits_mutation(request, local_browser_origins("127.0.0.1", 8765)) is allowed


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_safe_methods(method: str) -> None:
    request = Request(
        {
            "type": "http",
            "method": method,
            "headers": [(b"origin", b"https://evil.example")],
        }
    )
    assert permits_mutation(request, set())


@pytest.mark.parametrize("header", [b"origin", b"sec-fetch-site"])
def test_duplicate_signals_are_rejected(header: bytes) -> None:
    value = b"http://localhost:8765" if header == b"origin" else b"same-origin"
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "headers": [(header, value), (header, value)],
        }
    )
    assert not permits_mutation(request, local_browser_origins("127.0.0.1", 8765))


def test_origins_use_configured_host_and_port() -> None:
    assert local_browser_origins("meetings.local", 9000) == {
        "http://127.0.0.1:9000",
        "http://localhost:9000",
        "http://meetings.local:9000",
    }
    assert "http://localhost" in local_browser_origins("localhost", 80)
    assert "http://[::1]:8765" in local_browser_origins("::1", 8765)
