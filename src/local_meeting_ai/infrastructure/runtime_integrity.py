"""Installation attestations kept outside relocatable model and data directories.

Only controlled installers register a tree. Existing runtimes are never enrolled
by discovery or launch. The application installation is the trust boundary.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from local_meeting_ai.domain.errors import CapabilityUnavailableError
from local_meeting_ai.paths import installation_directory

_hash_cache: dict[tuple[object, ...], str] = {}


def registry_directory() -> Path:
    return installation_directory() / ".runtime-integrity"


def ensure_install_location(root: Path) -> None:
    if root.absolute() != root.resolve():
        raise CapabilityUnavailableError("Runtime installation refuses redirected directories")


def _record_path(root: Path) -> Path:
    identity = hashlib.sha256(str(root.absolute()).encode()).hexdigest()
    return registry_directory() / f"{identity}.json"


def _snapshot(root: Path, *, fresh: bool = False) -> dict[str, str]:
    if root.absolute() != root.resolve() or not root.is_dir():
        raise OSError("Runtime must be a regular directory")
    files = {}
    for directory, directories, filenames in os.walk(root, followlinks=False):
        for name in [*directories, *filenames]:
            path = Path(directory) / name
            if getattr(path, "is_junction", lambda: False)():
                raise OSError("Runtime links are not allowed")
            if path.is_symlink():
                if not path.resolve().is_relative_to(root.resolve()):
                    raise OSError("Runtime link escapes the verified tree")
                files[path.relative_to(root).as_posix() + ":link"] = os.readlink(path)
        for name in filenames:
            path = Path(directory) / name
            stat = path.stat()
            identity = (
                str(path),
                stat.st_dev,
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
            )
            digest = None if fresh else _hash_cache.get(identity)
            if digest is None:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if len(_hash_cache) > 50000:
                    _hash_cache.clear()
                _hash_cache[identity] = digest
            files[path.relative_to(root).as_posix()] = digest
    return files


def record_runtime(root: Path) -> None:
    """Called only after a successful verified download or fresh local build."""
    document = {"root": str(root.absolute()), "files": _snapshot(root, fresh=True)}
    registry = registry_directory()
    registry.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = registry / f"{uuid4().hex}.tmp"
    try:
        with temporary.open("x", encoding="utf-8") as output:
            os.chmod(temporary, 0o600)
            json.dump(document, output)
        temporary.replace(_record_path(root))
    finally:
        temporary.unlink(missing_ok=True)


def verify_runtime(root: Path, *, fresh: bool = False) -> bool:
    try:
        document = json.loads(_record_path(root).read_text(encoding="utf-8"))
        return (
            document.get("root") == str(root.absolute())
            and bool(document.get("files"))
            and document["files"] == _snapshot(root, fresh=fresh)
        )
    except (OSError, ValueError, AttributeError):
        return False


def require_verified_runtime(root: Path) -> None:
    if not verify_runtime(root, fresh=True):
        raise CapabilityUnavailableError(
            "Runtime integrity verification failed. Reinstall this runtime from Settings."
        )
