"""Offline coverage of the managed llama.cpp server launch."""
from __future__ import annotations

from pathlib import Path

import pytest

from services.installer import llamacpp


@pytest.mark.parametrize("oversized", [False, True])
def test_launch_rotates_a_large_log_and_closes_its_handle(tmp_path, monkeypatch, oversized):
    server, model = tmp_path / "llama-server", tmp_path / "model.gguf"
    server.touch()
    model.touch()
    log = tmp_path / "logs" / "llamacpp-server.log"
    log.parent.mkdir()
    log.write_bytes(b"old output\n")
    (log.parent / "llamacpp-server.log.1").write_bytes(b"older\n")
    monkeypatch.setattr(llamacpp.paths, "ROOT", tmp_path)
    monkeypatch.setattr(llamacpp, "LOG_MAX_BYTES", 1 if oversized else 1000)
    ready = iter([False, True])
    monkeypatch.setattr(llamacpp, "_http_models_ready", lambda _url: next(ready))
    handles = []
    monkeypatch.setattr(llamacpp.subprocess, "Popen", lambda _args, **kw: handles.append(
        (kw["stdout"], kw["stdout"].closed)))

    out = llamacpp.ensure_server_running({"server_path": str(server), "model_path": str(model)})

    assert out["launched"]
    handle, closed_at_spawn = handles[0]
    assert not closed_at_spawn and handle.closed
    previous = Path(f"{log}.1").read_bytes()
    if oversized:
        assert previous == b"old output\n" and log.read_bytes().startswith(b"[chudware] launching")
    else:
        assert previous == b"older\n" and log.read_bytes().startswith(b"old output\n[chudware]")
