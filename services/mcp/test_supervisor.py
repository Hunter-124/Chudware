"""The stdio supervisor swaps its worker on reload_server without dropping the client."""
from __future__ import annotations

import io
import json
import os
import sys
import textwrap
import threading
import time

from services.mcp.supervisor import Supervisor, should_supervise

# A minimal stand-in worker: answers initialize, reports its pid from any tools/call,
# and exits on the "crash" tool. It counts the initializes it saw on stderr.
_FAKE_WORKER = textwrap.dedent("""
    import json, os, sys
    for line in sys.stdin:
        m = json.loads(line)
        if m.get("method") == "initialize":
            out = {"jsonrpc": "2.0", "id": m["id"], "result": {"pid": os.getpid()}}
        elif m.get("method") == "tools/call":
            if m["params"]["name"] == "crash":
                os._exit(3)
            out = {"jsonrpc": "2.0", "id": m["id"], "result": {"pid": os.getpid(),
                   "worker_env": os.environ.get("CHUDWARE_MCP_WORKER")}}
        else:
            continue
        sys.stdout.write(json.dumps(out) + "\\n"); sys.stdout.flush()
""")


class _Pipe(io.RawIOBase):
    """A blocking line pipe for the supervisor's stdin."""
    def __init__(self):
        self._lines: list[bytes] = []
        self._cv = threading.Condition()
        self._closed = False

    def push(self, msg: dict | None) -> None:
        with self._cv:
            if msg is None:
                self._closed = True
            else:
                self._lines.append((json.dumps(msg) + "\n").encode())
            self._cv.notify_all()

    def readline(self, *_a) -> bytes:
        with self._cv:
            while not self._lines and not self._closed:
                self._cv.wait()
            return self._lines.pop(0) if self._lines else b""


class _Sink(io.RawIOBase):
    def __init__(self):
        self.msgs: list[dict] = []
        self._cv = threading.Condition()

    def write(self, data: bytes) -> int:
        with self._cv:
            for line in data.splitlines():
                self.msgs.append(json.loads(line))
            self._cv.notify_all()
        return len(data)

    def flush(self) -> None:
        pass

    def wait_id(self, msg_id, timeout=30.0) -> dict:
        end = time.monotonic() + timeout
        with self._cv:
            while True:
                for m in self.msgs:
                    if m.get("id") == msg_id:
                        return m
                left = end - time.monotonic()
                assert left > 0, f"no reply for {msg_id}: {self.msgs}"
                self._cv.wait(left)


def _start(tmp_path):
    script = tmp_path / "fake_worker.py"
    script.write_text(_FAKE_WORKER)
    inp, out = _Pipe(), _Sink()
    sup = Supervisor(inp=inp, out=out, worker_cmd=[sys.executable, str(script)])
    t = threading.Thread(target=sup.run, daemon=True)
    t.start()
    inp.push({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    out.wait_id(1)
    inp.push({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return sup, inp, out, t


def _call(inp, out, msg_id, name):
    inp.push({"jsonrpc": "2.0", "id": msg_id, "method": "tools/call",
              "params": {"name": name, "arguments": {}}})
    return out.wait_id(msg_id)


def test_reload_swaps_worker_and_keeps_connection(tmp_path):
    _sup, inp, out, t = _start(tmp_path)
    first = _call(inp, out, 2, "list_parts")["result"]
    assert first["worker_env"] == "1"
    reply = _call(inp, out, 3, "reload_server")["result"]
    assert reply["isError"] is False
    info = reply["structuredContent"]
    # Popen pids, which on a Windows venv are the launcher's, not the interpreter's.
    assert info["ok"] and info["previous_pid"] != info["worker_pid"]
    assert any(m.get("method") == "notifications/tools/list_changed" for m in out.msgs)
    # The replayed initialize is swallowed: the client never sees a second reply to it.
    assert len([m for m in out.msgs if m.get("id") == 1]) == 1
    second = _call(inp, out, 4, "list_parts")["result"]
    assert second["pid"] != first["pid"]
    inp.push(None)
    t.join(30)
    assert not t.is_alive()


def test_crashed_worker_fails_the_call_then_restarts(tmp_path):
    _sup, inp, out, t = _start(tmp_path)
    first = _call(inp, out, 2, "list_parts")["result"]
    err = _call(inp, out, 3, "crash")
    assert err["error"]["code"] == -32603 and "exited" in err["error"]["message"]
    again = _call(inp, out, 4, "list_parts")["result"]
    assert again["pid"] != first["pid"]
    inp.push(None)
    t.join(30)


def test_should_supervise_respects_worker_and_opt_out(monkeypatch):
    monkeypatch.delenv("CHUDWARE_MCP_WORKER", raising=False)
    monkeypatch.delenv("CHUDWARE_MCP_SUPERVISOR", raising=False)
    assert should_supervise()
    monkeypatch.setenv("CHUDWARE_MCP_WORKER", "1")
    assert not should_supervise()
    monkeypatch.delenv("CHUDWARE_MCP_WORKER")
    monkeypatch.setenv("CHUDWARE_MCP_SUPERVISOR", "0")
    assert not should_supervise()


def test_unsupervised_reload_server_explains_itself():
    from services.mcp import server
    res = server.reload_server()
    assert res["ok"] is False and res["error"] == "not_supervised"
