# Long-uptime and tech-debt audit — 2026-12-10

Read-only audit of hostd/IPC, the kernel, the GUI, the agent/MCP layer, the other Python
services, and a repo-wide debt sweep. Focus: state that grows with uptime, history or
document count, and work whose cost compounds. Every item below was traced in code;
items marked ✔ were re-verified independently. Subsystems found clean are listed at the end
so they are not re-audited.

## Outcome

The findings below are as first reported. Fixing them showed some to be wrong or unsafe to change;
this section is the current state.

**Fixed:** all of Tier 1 except that chat transcripts still load eagerly and keep their snapshot
copies (item 5); autosave epoch/cutoff, orphan listing, mfg `invalidations_`; component cache
byte budgets and document-hash eviction; ECAD/CAM undo byte budgets; `lastRemaining` on
`remove_setup`; `g_dep_registry`; GUI run slots, DAG traces, section state, toast map, handoff
poller; coordination boards, withheld steers, prestart cancels, MCP doc gates and native log,
BYOK tempdir cleanup; parts-hit cache, piping/DAG/AI-VC/metrics maps, PLM compare dirs, queued
OpenFOAM overlays, llama.cpp log. Sub-agent records are parsed once per change, never deleted.

**Left alone on purpose:**
- `state.owners`, `closedIds_`, cell-mode `connectionNonces_`/`handleOwners_`/`actors_`, mfg
  runs/approvals/gates: each guards routing, resurrection, tenancy or audit evidence, and hostd
  has no signal for when an entry is safe to drop.
- ECAD/CAM global lock: no existing commit pattern to reuse, and `cam_redo` does not bump
  `revision` (a bug to fix first), so unlocking could discard long results.
- `.daemon-seeds/*.json` files, the KiCad symbol registry, per-call thread pools.
- `ecad_thermal` airflow overlays (the result returns their path) and demo `metrics.top_ips`.

**Findings that were wrong:**
- `readLine` is not quadratic: it reads 16 KB only when no newline is buffered.
- Revoked cell actors are already excluded from polling.
- `raw_log.py` has a single production writer.
- The hostd and CEF FNV derivations are not duplicates; they use different bases and fallbacks.
- The simsuite `engine.*` cases were not dead; their modules had moved, and the imports now point
  at `services.*` and core RPCs. The `diag_*` scripts work, and the Renode probes are hand-run
  acceptance programs; all were kept.

## Tier 1 — functional cliffs and the largest compounding costs

| # | Where | Problem | Fix |
|---|-------|---------|-----|
| 1 ✔ | `services/browser/ratelimit.py:90-118` | Per-site (120) and per-process (600) fetch ceilings only ever increment; `reset_session_counts()` has no non-test caller. After 600 fetches the long-lived worker returns `policy_refused` for every vendor search until restart. | Sliding time window, or reset per search/job. |
| 2 ✔ | `core/api/libchudware.cpp:319-321` → `core/util/aicm_handoff.cpp:620` | Every `doc_compile_cpp` without `aicm_out` publishes a new `compile_N` shm segment + heap copy; release helpers only match `<doc>_r<rev>`, so they live until exit. `/dev/shm` is RAM; `map()` scans `g_cache` linearly. | Release after reply, or one fixed key. |
| 3 ✔ | `core/ecad/session.cpp:721-739`, `core/cam/session.cpp:184-201` | `*.ecad_journal.jsonl` / `*.cam_journal.jsonl` rewritten in full (≤100 / ≤50 snapshots) on every edit — ECAD under the global `g_mtx` — and nothing reads them. | Delete both flush functions. |
| 4 ✔ | `services/agent/subagent_registry.py:458-506` (polled every 4 s from `host/src/ui/ai/current_run_view.cpp:266`) | Globs and parses every sub-agent meta ever created and fully reads each transcript + steer file before truncating to `limit`; registry dir has no retention. | Retention on the dir; store `transcript_len` in meta; limit before per-record work. |
| 5 | `host/src/ui/copilot/conversations.cpp:1462-1531` (+ `:1136`, `:1150`, `:976`; `chat_message_snapshot.h:81`) | Each persist (≤1 Hz during turns) deep-compares, hashes and owner-binds every message of every resident conversation, archived included, on the GL thread; history held ~3× (live, snapshot `source`, cached `bytes`). | Per-conversation dirty/revision; drop `source`/`bytes` after write; lazy-load archived transcripts. |
| 6 ✔ | `core/doc/document.cpp:11421-11431` (key `:11316`) | While the rollback bar is set, truncated compiles merge into `body_cache` keyed by raw `TShape*` with no owning ref → unbounded growth until next full compile, and an address-reuse hazard (stale mesh for a new solid). | Hold the `TopoDS_Shape` in `CachedBody`; prune/cap in merge mode. |
| 7 | `services/browser/queue.py:81,142,574,591` | Terminal `ScrapeJob`s (hits, errors, `copy_context()`) never removed; 4 idle workers rescan all jobs every 5 s. | Cap terminal jobs by count/age; clear `job.context` on finish. |

## Tier 2 — unbounded per-session / per-doc maps (memory + linear scans)

**hostd / C++**
- `core/hostd/worker_bridge.cpp:648` — `state.owners[sid]` only erased when an extra worker is reaped; walked on every drain.
- `core/hostd/doc_registry.cpp:449` `closedIds_`; `core/hostd/autosave.cpp:625,684` `snapshotEpoch_` / `savedCutoff_` — one entry per closed doc forever (erase `savedCutoff_` on close; bound the others FIFO, don't clear epochs outright).
- `core/hostd/autosave.cpp:741-785` — `recoveryList`/`orphanCount` unzip-validate every orphan on every `daemon_status`/hello. Keep orphans (policy); cache validation by (path, mtime).
- `core/hostd/server.cpp:314,353,593,688` (cell mode) — `connectionNonces_`, `handleOwners_`, `actors_` never pruned; revoked actors keep listeners polled every 50 ms.
- `core/hostd/mfg_lane.cpp` — `gate_reports_`, `runs_`, `approvals_`, `invalidations_` grow per job.
- `core/doc/assembly.cpp:140-200,771`, `core/doc/session.cpp:8598` — three 128-entry LRUs (shapes, meshes, JSON) with no byte budget, not trimmed when assemblies close. `assembly.cpp:816` evicts `cache.begin()` (alphabetical), not LRU → re-hash cliff past 128 components.
- `core/ecad/session.cpp:63` — 100 full-board undo dumps, no byte budget (part docs already have `kUndoByteBudget` + spill); CAM same at 50.
- `core/cam/session.cpp:157,575` — `lastRemaining` never erased (also goes stale for `from_sim` stock after edits).
- `core/doc/session.cpp:29066` — `g_dep_registry` keeps empty keys; comment at `:28962` claims a reset that doesn't exist.
- `core/ecad/symlib.cpp:691` — process-global symbol registry, no unregister; leaks across tenants on a shared daemon.

**GUI**
- `host/src/core/app_state.cpp:1681` ✔ — `st.runs` slots never erased (deleted conversations keep `JobState`); walked every frame at `app.cpp:5884,6177` with a mutex per slot.
- `host/src/ui/ai/agent_dag.cpp:98,106` — `s_traces`/`s_fallback` never erased; `transcriptSig` O(messages) up to 5×/frame while the DAG view is open.
- `host/src/ui/feature_tree.cpp:4693` `s_secByDoc`; `host/src/app.cpp:4551` toast dedupe map.

**Agent / MCP (Python)**
- `services/agent/coordination.py:404` ✔ — one `CoordinationBoard` per run, `drop_board` never called outside tests.
- `services/agent/omp_host.py:754` withdrawn steers (with base64 images) survive `close_session`; `:1965` prestart cancels for unknown run ids never expire.
- `services/agent/worker_rpc.py:1680,1699` — `_SESSION_DAEMON_GENERATIONS` + `.daemon-seeds/*.json` never removed.
- `services/mcp/server.py:1716` `_DOC_GATES` (use `WeakValueDictionary` like `_PROJECT_SAVE_LOCKS`); `:1809` native stdout log is unrotated and shares one `/tmp` name across parallel MCP servers.
- `services/agent/raw_log.py:28-53` — full-file line recount whenever two processes append to one log (quadratic).
- `services/agent/omp_host.py:4589` — tempdir cleanup skipped when client stop times out (move to `finally`).

**Other services**
- Temp/disk growth: OpenFOAM overlays (`services/sim/overlay.py:131,272,318`, never read or unlinked); PLM visual compare `mkdtemp` per compare (`services/plm/worker_rpc.py:511`, also `services/mcp/plm_tools.py:473`).
- Never-pruned maps: `services/browser/adapters/parts_provider.py:50,93` (every search hit), `services/piping/worker_rpc.py:19`, `services/plm/ai_vc.py:103,110`, `services/dag/session.py:37`, `web/demo/metrics.py:69` (in-memory days not trimmed).
- `services/installer/llamacpp.py:254` — log fd leaked per relaunch; log never rotated.

## Tier 3 — contention and per-call overhead

- `core/ecad/session.cpp:1857,1878`, `core/cam/session.cpp:519,554,701` — autoroute / fill / generate / simulate hold the process-global `g_mtx`; snapshot-compute-commit like `ecad_simulate`.
- Four hand-rolled `std::vector<std::thread>` per-call pools (`core/doc/session.cpp:7842,8849,15603`, `core/doc/assembly.cpp:1856`) + `std::async` per background task (`session.cpp:786`) → use one shared pool.
- `services/ipc/ipc_transport.cpp:156` — `readBuf_.erase(0, …)` per line (quadratic on bursts).
- `core/hostd/hostd_log.cpp:67` — `file_size` stat per log line.
- `host/src/ui/feature_tree.cpp:6821` — legacy handoff poller stats files every frame.
- `core/agent/http.cpp` — new curl handle per request (no connection reuse; not compounding).

## Dead code and debt (removable)

- **Dead GUI sources ✔:** `host/src/ui/component_features.{cpp,h}`, `host/src/ui/oauth_capture.{cpp,h}` (~650 lines + CMake rows).
- **Dead ECAD/CAM journal writers** (Tier 1 #3) and `services/formats/formats.py:700` `_cached_import`.
- **`engine.*` imports outside the audit's roots:** `benchmarks/simsuite/*_bench.py` (7 files) and `core/tests/data/gen_r4e6_fixtures.py`; `scripts/oracle_import_audit.py:35` `SCAN_ROOTS` omits `benchmarks/`, `core/tests/`.
- **Unreferenced:** `services/agent/pipeline/workflow_router.py` (+test), `services/agent/scripts/diag_{providers,xai}.py` (import a missing module), Renode probe firmware under `core/firmware/renode/{tests,fixtures}`, `scripts/sim_icons.py`, several `tools/*_verify.py` / `profile_*.py`, `scripts/qualify_mfg_{e3,printer}.sh`. ~5–6k lines total; confirm the tools are not personal one-offs before deleting.
- **Duplication:** hostd socket-path/FNV derivation in `services/mcp/daemon_bridge.py` and `services/browser/cef_client.py` (+ hand-derived in two scripts) — the bug class behind the earlier FNV mismatch; identical `RpcClient` in `scripts/qualify_mfg_{e3,printer}.py`; 7 atomic-write helpers; legacy `{"Billet","AI-CAD"}` list ×5 in C++; background-method list duplicated between `background_query.h` and `async_rpc.cpp` (already drifted).
- **Stale references:** docstrings in `services/{dag,deliverables,plm}/worker_rpc.py` saying "registered in `engine/worker.py`"; `mcp_setup.bat:48`; `requirements.txt:26`. (`aicad.*` schema IDs are wire contracts — leave.)
- **Config cruft:** `requirements.txt:54-56` pins `scikit-fem`, `meshio`, `pyamg` with no imports; `CHUDWARE_BUILD_CORE` option never OFF; `CMakePresets.json` could use a hidden base preset.
- **Hygiene:** `.claude/launch.json` untracked (only `settings.local.json` ignored); `graphify-out/` and `parts/` ignored only via `.git/info/exclude`; duplicate tracked blobs (`services/structural/data/enr_rates.json`, `assets/logo_icon.png`, fonts across three trees). ~22 GB of ignored runtime data inside the checkout (`scratch/` 18 GB, `graphify-out/` 3.9 GB, `benchmarks/artifact_validity/runs/` 407 MB).

## Checked and clean

hostd child reaping, per-connection threads, `liveTurns_`/`inflight_`, `subs_`, `mutationLocks_` sweep; part-doc undo/checkpoints, asm tess cache, FEA caches, sim job maps; renderer mesh cache, thumbnail textures, CEF texture release, log/toast rings; OMP session/run maps, event and bridge queues, `TurnConnections`, `cad_common` caches; PLM vault/gitbind caches, browser page cache, embed sessions, parts live jobs, web gateway grants/CSP/socket maps, sim job SQLite pruning.
