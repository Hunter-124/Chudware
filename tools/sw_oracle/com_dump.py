"""Dump a SolidWorks part's feature tree through COM as a golden oracle for the native reader.

The native SLDPRT feature-tree reader (``services/sw_import/sw_native``) must reproduce what
SolidWorks itself reports. This tool records that report, once, while a SolidWorks install is
available, so the native reader can be checked against it on any machine afterwards.

Per part it writes one JSON file:

  * ``ir``        — the COM extractor's intermediate representation (``part_to_dict``), the exact
                    shape the native reader must produce;
  * ``tree``      — every FeatureManager node in order: SolidWorks feature ID (the id the
                    Parasolid ``FACE_ID_2001`` attribute and ``swXmlContents/KeyWords`` use), type,
                    parents and children (references), display dimensions (full name, value,
                    driven state) and the faces each feature owns (surface type, box centre, area);
  * ``mass``      — volume (mm^3), surface area (mm^2) and centre of mass (mm).

Needs SolidWorks + pywin32 and ``CHUDWARE_SOLIDWORKS_COM=1``. Usage::

    python -m tools.sw_oracle.com_dump --one PART.SLDPRT --out PART.json
    python -m tools.sw_oracle.com_dump --list files.txt --out-dir DIR [--timeout 180]

``--list`` runs every part in its own process with a timeout. A part that hangs or crashes
SolidWorks is recorded as failed, and only hidden SolidWorks instances (no window) are recycled:
a SolidWorks the user has open is never touched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

MM = 1000.0
_SURF_ID = {4001: "plane", 4002: "cylinder", 4003: "cone", 4004: "sphere", 4005: "torus",
            4006: "bspline", 4007: "blend", 4008: "offset", 4009: "extrusion",
            4010: "revolution"}


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 — COM accessors fail per object; record what works
        return default


def _dims(feat, cast) -> list[dict]:
    out = []
    dn = _safe(feat.GetFirstDisplayDimension)
    guard = 0
    while dn is not None and guard < 5000:
        guard += 1
        d = _safe(lambda: dn.GetDimension2(0))
        if d is not None:
            v = _safe(lambda: d.GetSystemValue3(1, ""))
            val = v[0] if isinstance(v, (list, tuple)) else v
            ddn = _safe(lambda: cast(dn, "IDisplayDimension"))
            out.append({
                "full_name": _safe(lambda: str(d.FullName)),
                "value_si": _safe(lambda: float(val)),
                "type": _safe(lambda: int(ddn.Type2)) if ddn is not None else None,
                "driven": _safe(lambda: int(d.DrivenState)),
                "read_only": _safe(lambda: bool(d.ReadOnly)),
            })
        dn = _safe(dn.GetNext3)
    return out


_FACE_CAP = 64   # faces sampled per feature; COM face queries dominate on large parts


def _faces(feat, cast) -> list[dict]:
    out = []
    for fc in (_safe(lambda: list(feat.GetFaces() or []), []) or [])[:_FACE_CAP]:
        face = _safe(lambda: cast(fc, "IFace2"))
        if face is None:
            continue
        box = _safe(lambda: list(face.GetBox()))
        surf = _safe(lambda: cast(face.GetSurface(), "ISurface"))
        sid = _safe(lambda: int(surf.Identity())) if surf is not None else None
        out.append({
            "surface": _SURF_ID.get(sid, sid),
            "box_center_mm": ([round((box[i] + box[i + 3]) / 2 * MM, 6) for i in range(3)]
                              if box and len(box) == 6 else None),
            "area_mm2": _safe(lambda: round(float(face.GetArea()) * MM * MM, 6)),
        })
    return out


def _names(objs) -> list[str]:
    return [str(_safe(lambda o=o: o.Name, "?")) for o in (objs or [])]


def dump_one(path: str) -> dict:
    import pythoncom
    import win32com.client as win32
    from services.sw_import import sw_feature_import as sfi

    pythoncom.CoInitialize()
    cast = sfi._cast
    src = str(Path(path).resolve())
    t0 = time.time()
    ir = sfi.part_to_dict(sfi.extract_part(src))   # opens, walks and closes the part
    sw = cast(win32.Dispatch("SldWorks.Application"), "ISldWorks")
    sw.Visible = False
    ret = sw.OpenDoc6(src, 1, 1, "", 0, 0)
    model = ret[0] if isinstance(ret, tuple) else ret
    if model is None:
        raise RuntimeError(f"SolidWorks could not open {src}")
    model = cast(model, "IModelDoc2")
    tree, mass = [], None
    try:
        feat = model.FirstFeature()
        while feat is not None:
            feat = cast(feat, "IFeature")
            tree.append({
                "name": _safe(lambda: str(feat.Name)),
                "type": _safe(lambda: str(feat.GetTypeName2())),
                "id": _safe(lambda: int(feat.GetID())),
                "suppressed": _safe(lambda: bool(feat.IsSuppressed())),
                "parents": _names(_safe(lambda: feat.GetParents())),
                "children": _names(_safe(lambda: feat.GetChildren())),
                "dims": _dims(feat, cast),
                "face_count": _safe(lambda: int(feat.GetFaceCount())),
                "faces": _faces(feat, cast),
            })
            # Sub-features (a sketch under an extrude, etc.) are visited in tree order too.
            sub = _safe(feat.GetFirstSubFeature)
            while sub is not None:
                sub = cast(sub, "IFeature")
                tree[-1].setdefault("sub_features", []).append(
                    {"name": _safe(lambda: str(sub.Name)),
                     "type": _safe(lambda: str(sub.GetTypeName2())),
                     "id": _safe(lambda: int(sub.GetID()))})
                sub = _safe(sub.GetNextSubFeature)
            feat = _safe(feat.GetNextFeature)
        mp = _safe(lambda: model.Extension.CreateMassProperty())
        if mp is not None:
            com = _safe(lambda: list(mp.CenterOfMass))
            mass = {"volume_mm3": _safe(lambda: float(mp.Volume) * 1e9),
                    "area_mm2": _safe(lambda: float(mp.SurfaceArea) * 1e6),
                    "com_mm": [c * MM for c in com] if com else None}
    finally:
        _safe(lambda: sw.CloseDoc(model.GetTitle()))
    return {"schema": "chudware-sw-oracle/1", "source": src,
            "sha256": hashlib.sha256(Path(src).read_bytes()).hexdigest(),
            "seconds": round(time.time() - t0, 2), "ir": ir, "tree": tree, "mass": mass}


def _hidden_sw_pids() -> list[int]:
    """SLDWORKS processes without a window: automation instances, safe to recycle."""
    ps = ("Get-Process SLDWORKS -ErrorAction SilentlyContinue | "
          "Where-Object { $_.MainWindowHandle -eq 0 -and $_.StartTime } | "
          "ForEach-Object { $_.Id }")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True)
    return [int(x) for x in r.stdout.split() if x.strip().isdigit()]


def _recycle_hidden_sw() -> None:
    for pid in _hidden_sw_pids():
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)


def _out_name(path: str) -> str:
    stem = Path(path).stem
    h = hashlib.sha1(str(Path(path).resolve()).lower().encode()).hexdigest()[:10]
    return f"{stem}.{h}.json"


def run_list(list_file: str, out_dir: str, timeout: float) -> None:
    files = [ln.strip() for ln in Path(list_file).read_text(encoding="utf-8").splitlines()
             if ln.strip()]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    index_path = out / "index.json"
    index = json.loads(index_path.read_text()) if index_path.exists() else {}
    for i, f in enumerate(files):
        target = out / _out_name(f)
        if target.exists() or index.get(f, {}).get("status") == "failed":
            continue
        t0 = time.time()
        try:
            r = subprocess.run([sys.executable, "-m", "tools.sw_oracle.com_dump", "--one", f,
                                "--out", str(target)], capture_output=True, text=True,
                               timeout=timeout)
            ok = r.returncode == 0 and target.exists()
            err = None if ok else (r.stderr.strip().splitlines() or ["?"])[-1][:400]
        except subprocess.TimeoutExpired:
            ok, err = False, f"timed out after {timeout:.0f}s"
        if not ok:
            _recycle_hidden_sw()
        index[f] = {"status": "ok" if ok else "failed", "json": target.name if ok else None,
                    "error": err, "seconds": round(time.time() - t0, 1)}
        index_path.write_text(json.dumps(index, indent=1))
        print(f"[{i + 1}/{len(files)}] {'ok ' if ok else 'ERR'} {f} {err or ''}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--one")
    ap.add_argument("--out")
    ap.add_argument("--list")
    ap.add_argument("--out-dir")
    ap.add_argument("--timeout", type=float, default=180.0)
    a = ap.parse_args()
    if a.one:
        data = dump_one(a.one)
        Path(a.out).write_text(json.dumps(data, indent=1))
        return 0
    if a.list and a.out_dir:
        run_list(a.list, a.out_dir, a.timeout)
        return 0
    ap.print_usage()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
