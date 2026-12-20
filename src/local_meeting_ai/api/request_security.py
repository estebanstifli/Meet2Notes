from __future__ import annotations

from starlette.requests import Request


def local_browser_origins(host: str, port: int) -> set[str]:
    """Use configured addresses, never the incoming Host or forwarded headers."""
    origins = set()
    for hostname in {"127.0.0.1", "localhost", host.lower()}:
        authority = f"[{hostname}]" if ":" in hostname else hostname
        origins.add(f"http://{authority}:{port}")
        if port == 80:
            origins.add(f"http://{authority}")
    return origins


def permits_mutation(request: Request, allowed_origins: set[str]) -> bool:
    """Reject browser cross-origin writes while retaining native API clients."""
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return True

    origins = request.headers.getlist("origin")
    sites = request.headers.getlist("sec-fetch-site")
    # Conflicting or malformed signals must not override an explicit rejection.
    if len(origins) > 1 or len(sites) > 1:
        return False
    if origins and origins[0] not in allowed_origins:
        return False
    if sites:
        return sites[0] in {"same-origin", "none"}
    if origins:
        return True
    # MCP and other native clients send no browser origin/fetch metadata.
    return not any(name.startswith("sec-fetch-") for name in request.headers)
