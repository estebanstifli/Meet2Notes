from __future__ import annotations

import os
import shutil
from unittest.mock import Mock

import pytest

from local_meeting_ai.domain.errors import CapabilityUnavailableError
from local_meeting_ai.infrastructure import bonsai_assets, runtime_integrity


def test_forged_marker_does_not_authorize_execution(tmp_path):
    root = bonsai_assets.runtime_directory(tmp_path)
    root.mkdir(parents=True)
    (root / ".verified").write_text(bonsai_assets.RELEASE)
    (root / "llama-server.exe").write_bytes(b"not trusted")
    (root / "llama-server").write_bytes(b"not trusted")
    assert bonsai_assets.runtime_executable(tmp_path) is None


def test_runtime_tampering_is_rejected_even_with_restored_size_and_mtime(tmp_path):
    root = tmp_path / "models" / "runtime"
    root.mkdir(parents=True)
    binary = root / "runtime.exe"
    binary.write_bytes(b"trusted")
    runtime_integrity.record_runtime(root)
    assert runtime_integrity.verify_runtime(root)
    stamp = binary.stat()
    binary.write_bytes(b"changed")
    os.utime(binary, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(CapabilityUnavailableError):
        runtime_integrity.require_verified_runtime(root)


def test_libraries_extra_files_and_relocated_copies_are_not_trusted(tmp_path):
    root = tmp_path / "original"
    root.mkdir()
    (root / "server").write_bytes(b"executable")
    library = root / "dependency.dll"
    library.write_bytes(b"original library")
    runtime_integrity.record_runtime(root)
    copied = tmp_path / "relocated"
    shutil.copytree(root, copied)
    assert not runtime_integrity.verify_runtime(copied)
    library.write_bytes(b"replacement")
    assert not runtime_integrity.verify_runtime(root)
    library.write_bytes(b"original library")
    injected = root / "injected.dll"
    injected.write_bytes(b"injected")
    assert not runtime_integrity.verify_runtime(root)
    injected.unlink()
    assert runtime_integrity.verify_runtime(root)


def test_nemotron_cannot_launch_a_forged_environment(tmp_path, monkeypatch):
    from local_meeting_ai.adapters.diarization.nemotron3 import Nemotron3DiarizationEngine

    engine = Nemotron3DiarizationEngine(tmp_path)
    monkeypatch.setattr(engine, "_installed", lambda: True)
    launch = Mock()
    monkeypatch.setattr("local_meeting_ai.adapters.diarization.nemotron3.subprocess.Popen", launch)
    try:
        with pytest.raises(CapabilityUnavailableError):
            engine._ensure_worker()
        launch.assert_not_called()
    finally:
        engine.shutdown()


def test_vibeasr_does_not_discover_untrusted_executables(tmp_path):
    from local_meeting_ai.adapters.transcription.vibevoice import VibeVoiceBitNetEngine

    engine = VibeVoiceBitNetEngine(tmp_path)
    filename = "asr_infer.exe" if os.name == "nt" else "asr_infer"
    binary = engine.model_dir / "runtime-source" / "build" / "bin" / filename
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"untrusted")
    try:
        assert engine._runtime_binary() is None
        runtime_integrity.record_runtime(engine.model_dir / "runtime-source")
        assert engine._runtime_binary() == binary
        binary.write_bytes(b"modified")
        assert engine._runtime_binary() is None
    finally:
        engine.shutdown()
