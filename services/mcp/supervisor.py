"""Stdio supervisor for the external MCP server: live code reload without a reconnect.

``python -m services.mcp.server`` used to BE the server: one interpreter imported every
tool module once and served them until the client hung up. A client keeps that process
for its whole session, and nothing a session can do restarts it (restarting the desktop
app does not either), so a fix to ``services/mcp/*.py`` never reached a running session.

Now that entry point starts this small relay instead. It owns the client's stdio pipe and
runs the real server as a child (``CHUDWARE_MCP_WORKER=1``), copying newline-delimited
JSON-RPC both ways. The ``reload_server`` tool is answered HERE, not by the worker: the
relay closes the old worker's stdin (so it runs its normal shutdown save and detaches),
starts a new worker on the current code, replays the client's ``initialize`` handshake to
it, and tells the client ``notifications/tools/list_changed``. The client keeps the same
connection. Documents live in ``chudware-hostd``, which keeps a detached agent document
for 30 minutes, so open parts and drawings survive; ``list_parts`` shows them.

A worker that dies on its own (an engine crash) no longer ends the connection either: its
in-flight calls get an error and the next call starts a fresh worker.

The relay imports nothing from the tool modules and keeps no tool state, so it rarely
needs changing itself; a change HERE still needs a reconnect. Opt out with
``CHUDWARE_MCP_SUPERVISOR=0``. The compiled build (``--module mcp``) runs unsupervised.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

WORKER_ENV = "CHUDWARE_MCP_WORKER"
RELOAD_TOOL = "reload_server"
_REINIT_ID = "__chudware_supervisor_reinit__"
_REPO_ROOT = Path(__file__).resolve().parents[2]


def should_supervise() -> bool:
    """True in the client-facing process of a source (``-m``) launch."""
    if os.environ.get(WORKER_ENV):
        return False
    if os.environ.get("CHUDWARE_MCP_SUPERVISOR", "1").strip() == "0":
        return False
    return not getattr(sys, "frozen", False)


def _json_line(msg: dict) -> bytes:
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def _id_key(msg_id) -> str:
    return json.dumps(msg_id, sort_keys=True)


class _Worker:
    def __init__(self, proc: subprocess.Popen, generation: int):
        self.proc = proc
        self.generation = generation
        self.reinit_done = threading.Event()
        self.retiring = False


class Supervisor:
    def __init__(self, inp=None, out=None, worker_cmd: list[str] | None = None,
                 worker_env: dict | None = None):
        self._inp = inp if inp is not None else sys.stdin.buffer
        self._out = out if out is not None else sys.stdout.buffer
        self._cmd = worker_cmd or [sys.executable, "-m", "services.mcp.server", *sys.argv[1:]]
        env = dict(os.environ if worker_env is None else worker_env)
        env[WORKER_ENV] = "1"
        root = str(_REPO_ROOT)
        paths = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
        if root not in paths:
            env["PYTHONPATH"] = os.pathsep.join([root, *paths])
        self._env = env
        self._out_lock = threading.Lock()
        self._swap_lock = threading.RLock()   # held while a worker starts or is replaced
        self._worker: _Worker | None = None
        self._generation = 0
        self._pending: dict[str, int] = {}    # request id -> generation that owns it
        self._pending_lock = threading.Lock()
        self._init_request: dict | None = None
        self._initialized_note: dict | None = None
        self._reloads = 0

    # ----------------------------------------------------------------- output
    def _send(self, msg: dict) -> None:
        self._send_raw(_json_line(msg))

    def _send_raw(self, data: bytes) -> None:
        with self._out_lock:
            try:
                self._out.write(data)
                self._out.flush()
            except (OSError, ValueError):
                pass  # client gone; the stdin EOF path ends the process

    def _log(self, text: str) -> None:
        print(f"[services.mcp.supervisor] {text}", file=sys.stderr, flush=True)

    # ----------------------------------------------------------------- workers
    def _spawn(self) -> _Worker:
        self._generation += 1
        proc = subprocess.Popen(self._cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                env=self._env, cwd=os.getcwd())
        worker = _Worker(proc, self._generation)
        threading.Thread(target=self._pump_worker, args=(worker,),
                         name=f"chudware-mcp-worker-{worker.generation}", daemon=True).start()
        return worker

    def _write_worker(self, worker: _Worker, data: bytes) -> bool:
        try:
            worker.proc.stdin.write(data)
            worker.proc.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def _replay_handshake(self, worker: _Worker, timeout_s: float = 180.0) -> bool:
        """Give a replacement worker the client's initialize; swallow its reply."""
        if self._init_request is None:
            worker.reinit_done.set()
            return True
        req = dict(self._init_request, id=_REINIT_ID)
        if not self._write_worker(worker, _json_line(req)):
            return False
        if not worker.reinit_done.wait(timeout_s):
            return False
        if self._initialized_note is not None:
            self._write_worker(worker, _json_line(self._initialized_note))
        return True

    def _ensure_worker(self) -> _Worker | None:
        with self._swap_lock:
            w = self._worker
            if w is not None and w.proc.poll() is None:
                return w
            self._worker = None
            w = self._spawn()
            if not self._replay_handshake(w):
                self._stop(w, budget_s=5.0)
                return None
            self._worker = w
            return w

    def _stop(self, worker: _Worker, budget_s: float) -> None:
        worker.retiring = True
        try:
            worker.proc.stdin.close()  # stdio EOF -> the worker's normal shutdown save
        except (OSError, ValueError):
            pass
        try:
            worker.proc.wait(timeout=budget_s)
        except subprocess.TimeoutExpired:
            worker.proc.kill()
            try:
                worker.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass

    def _pump_worker(self, worker: _Worker) -> None:
        stream = worker.proc.stdout
        for line in iter(stream.readline, b""):
            try:
                msg = json.loads(line)
            except ValueError:
                msg = None
            if isinstance(msg, dict) and "id" in msg and "method" not in msg:
                if msg.get("id") == _REINIT_ID:
                    worker.reinit_done.set()
                    continue
                with self._pending_lock:
                    self._pending.pop(_id_key(msg.get("id")), None)
            self._send_raw(line if line.endswith(b"\n") else line + b"\n")
        worker.proc.wait()
        worker.reinit_done.set()  # unblock a handshake waiting on a worker that died
        self._fail_pending(worker)

    def _fail_pending(self, worker: _Worker) -> None:
        with self._pending_lock:
            lost = [k for k, g in self._pending.items() if g == worker.generation]
            for k in lost:
                del self._pending[k]
        why = ("the Chudware MCP worker was reloaded while this call ran; retry it"
               if worker.retiring else
               f"the Chudware MCP worker exited (code {worker.proc.returncode}); "
               "a fresh worker starts on the next call — retry it")
        for k in lost:
            self._send({"jsonrpc": "2.0", "id": json.loads(k),
                        "error": {"code": -32603, "message": why}})
        if not worker.retiring:
            self._log(f"worker {worker.proc.pid} exited with {worker.proc.returncode}")

    # ----------------------------------------------------------------- reload
    def reload(self) -> dict:
        t0 = time.monotonic()
        budget = float(os.environ.get("CHUDWARE_MCP_SHUTDOWN_SAVE_S", "20") or 20) + 15.0
        with self._swap_lock:
            old = self._worker
            self._worker = None
            old_pid = old.proc.pid if old is not None else None
            if old is not None:
                self._stop(old, budget)
            new = self._ensure_worker()
        if new is None:
            return {"ok": False, "error": "worker_start_failed",
                    "previous_pid": old_pid,
                    "hint": "the new worker did not finish starting; see the MCP server log. "
                            "The next tool call retries the start."}
        self._reloads += 1
        self._send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        return {"ok": True, "reloaded": True, "previous_pid": old_pid,
                "worker_pid": new.proc.pid, "generation": new.generation,
                "reloads": self._reloads, "seconds": round(time.monotonic() - t0, 2),
                "note": "Later tool calls run the current services/mcp code. Open documents "
                        "stay in chudware-hostd; call list_parts() for their ids."}

    def _answer_reload(self, msg: dict) -> None:
        try:
            result = self.reload()
        except Exception as exc:  # noqa: BLE001 — answer the client whatever happens
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self._send({"jsonrpc": "2.0", "id": msg.get("id"), "result": {
            "content": [{"type": "text", "text": json.dumps(result)}],
            "structuredContent": result,
            "isError": not result.get("ok", False)}})

    # ----------------------------------------------------------------- client side
    def handle_client_line(self, line: bytes) -> None:
        try:
            msg = json.loads(line)
        except ValueError:
            msg = None
        if isinstance(msg, dict):
            method = msg.get("method")
            if method == "initialize":
                self._init_request = msg
            elif method == "notifications/initialized":
                self._initialized_note = msg
            elif (method == "tools/call" and "id" in msg
                  and (msg.get("params") or {}).get("name") == RELOAD_TOOL):
                threading.Thread(target=self._answer_reload, args=(msg,),
                                 name="chudware-mcp-reload", daemon=True).start()
                return
        worker = self._ensure_worker()
        if worker is None:
            if isinstance(msg, dict) and "id" in msg and "method" in msg:
                self._send({"jsonrpc": "2.0", "id": msg["id"], "error": {
                    "code": -32603, "message": "the Chudware MCP worker failed to start"}})
            return
        if isinstance(msg, dict) and "id" in msg and "method" in msg:
            with self._pending_lock:
                self._pending[_id_key(msg["id"])] = worker.generation
        if not self._write_worker(worker, line if line.endswith(b"\n") else line + b"\n"):
            # It died between the check and the write; its pump fails the pending entry.
            pass

    def run(self) -> int:
        with self._swap_lock:
            self._worker = self._spawn()   # warm the worker before the client's first call
        for line in iter(self._inp.readline, b""):
            if line.strip():
                self.handle_client_line(line)
        with self._swap_lock:
            w = self._worker
            self._worker = None
        if w is not None:
            budget = float(os.environ.get("CHUDWARE_MCP_SHUTDOWN_SAVE_S", "20") or 20) + 15.0
            self._stop(w, budget)
        return 0


def run() -> int:
    return Supervisor().run()
