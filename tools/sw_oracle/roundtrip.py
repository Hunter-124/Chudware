"""Round-trip SolidWorks parts through Chudware, as the import_part / export_solidworks tools do.

    python -m tools.sw_oracle.roundtrip --list PARTS.txt --out RESULTS.jsonl
                                        [--oracle-dir DIR] [--export-dir DIR] [--limit N]

For every part: ``import_part`` (SolidWorks COM off, so the native lanes run): the exact native
body, then the part's own feature tree read from the file and rebuilt. Records whether the tree
was adopted (``feature_source``), why not, and the volumes of the exact body, the rebuild and,
with ``--oracle-dir``, what SolidWorks itself measured (``com_dump``'s mass properties).

With ``--export-dir`` (and ``CHUDWARE_SOLIDWORKS_COM=1`` for that step only), every adopted tree
is sent back with ``export_solidworks(method="com")``: SolidWorks rebuilds it as native features
and checks its own volume against Chudware's; the saved .SLDPRT is then imported again natively
and its tree compared with the first import's. One JSON line per part goes to ``--out``.

Use a private engine (``CHUDWARE_ENGINE_DAEMON=0``, ``CHUDWARE_LIBCHUDWARE=<dll>``) so the
documents never reach the user's live daemon.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from services.mcp import cad_exchange_tools as M


class _Tools:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self, *args, **kwargs):
        def deco(fn):
            self.tools[kwargs.get("name") or fn.__name__] = fn
            return fn
        return deco


def _oracle_volumes(odir: str | None) -> dict[str, float]:
    if not odir:
        return {}
    out = {}
    index = json.loads((Path(odir) / "index.json").read_text())
    for src, e in index.items():
        if e.get("status") == "ok":
            mass = json.loads((Path(odir) / e["json"]).read_text()).get("mass") or {}
            if mass.get("volume_mm3"):
                out[os.path.normcase(os.path.abspath(src))] = mass["volume_mm3"]
    return out


def _close(*doc_ids) -> None:
    for d in doc_ids:
        if d:
            try:
                M.cb.call("doc_close", {"doc_id": d})
            except Exception:  # noqa: BLE001
                pass


def _volume(doc_id):
    try:
        return M.cb.call("eval_mass", {"doc_id": doc_id, "density_g_cm3": 1.0}).get("volume_mm3")
    except Exception:  # noqa: BLE001
        return None


def _tree_kinds(doc_id) -> list[str]:
    try:
        tree = M.cb.call("doc_tree", {"doc_id": doc_id}).get("tree") or {}
    except Exception:  # noqa: BLE001
        return []
    return [f.get("type") for f in tree.get("features") or []]


def roundtrip(tools: dict, path: str, sw_volume, export_dir: str | None) -> dict:
    row: dict = {"part": path, "sw_volume_mm3": sw_volume}
    t0 = time.time()
    os.environ.pop("CHUDWARE_SOLIDWORKS_COM", None)
    r = json.loads(tools["import_part"](path))
    row["import_s"] = round(time.time() - t0, 1)
    row["ok"] = r.get("ok")
    row["fidelity"] = r.get("import_fidelity")
    row["feature_source"] = r.get("feature_source") if r.get("feature_resolved") else None
    row["why_not_tree"] = (r.get("feature_recovery") or {}).get("solidworks_com")
    ref = r.get("ref_doc_id") or ((r.get("feature_recovery") or {}).get("ref_doc_id"))
    doc = r.get("doc_id")
    row["exact_volume_mm3"] = _volume(ref or doc)
    if row["feature_source"]:
        row["rebuilt_volume_mm3"] = _volume(doc)
        row["kinds"] = _tree_kinds(doc)
    if export_dir and row["feature_source"] == "solidworks_tree":
        out = os.path.join(export_dir, Path(path).stem + ".SLDPRT")
        os.environ["CHUDWARE_SOLIDWORKS_COM"] = "1"
        try:
            e = json.loads(tools["export_solidworks"](path=out, doc_id=doc, method="com"))
        finally:
            os.environ.pop("CHUDWARE_SOLIDWORKS_COM", None)
        row["export"] = {k: e.get(k) for k in ("ok", "fidelity", "verify", "error",
                                               "unsupported", "degraded")}
        if e.get("ok") and os.path.isfile(out):
            back = json.loads(tools["import_part"](out))
            row["reimport"] = {
                "feature_source": back.get("feature_source") if back.get("feature_resolved")
                else None,
                "why_not_tree": (back.get("feature_recovery") or {}).get("solidworks_com"),
                "volume_mm3": _volume(back.get("doc_id")),
                "kinds": _tree_kinds(back.get("doc_id"))}
            _close(back.get("doc_id"), back.get("ref_doc_id"),
                   (back.get("feature_recovery") or {}).get("doc_id"))
    _close(doc, ref, (r.get("feature_recovery") or {}).get("doc_id"))
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--oracle-dir")
    ap.add_argument("--export-dir")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args()
    M._publish_current = lambda *args, **kwargs: None   # never touch the user's handoff dir
    host = _Tools()
    M.register_cad_exchange_tools(host)
    volumes = _oracle_volumes(a.oracle_dir)
    parts = [p.strip() for p in Path(a.list).read_text(encoding="utf-8").splitlines()
             if p.strip() and p.strip().lower().endswith(".sldprt")]
    done = set()
    if os.path.exists(a.out):
        done = {json.loads(x)["part"] for x in Path(a.out).read_text().splitlines() if x}
    if a.export_dir:
        os.makedirs(a.export_dir, exist_ok=True)
    n = 0
    for p in parts:
        if p in done:
            continue
        if a.limit and n >= a.limit:
            break
        n += 1
        try:
            row = roundtrip(host.tools, p, volumes.get(os.path.normcase(os.path.abspath(p))),
                            a.export_dir)
        except Exception as exc:  # noqa: BLE001
            row = {"part": p, "error": repr(exc)}
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps({k: row.get(k) for k in ("part", "feature_source", "why_not_tree",
                                                    "exact_volume_mm3", "rebuilt_volume_mm3",
                                                    "sw_volume_mm3", "error")})[:400], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
