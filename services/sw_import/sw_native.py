"""Read a SolidWorks part's FEATURE TREE from the file itself, without SolidWorks.

Produces the same intermediate representation (:class:`SWPart`) that the COM extractor
(``sw_feature_import``) builds from a running SolidWorks, so ``sw_translate`` rebuilds either one
into an editable Chudware tree, and the import keeps its volume check against the exact body.

Sources, all inside the .sldprt:

* ``swXmlContents/KeyWords`` (UTF-8 XML): the FeatureManager nodes with id, name and type.
* ``Contents/Config-<n>-ResolvedFeatures``: the feature tree as an MFC archive. A feature
  record is found by its name (a CString, ``ff fe ff <len> <utf-16>``) followed 7 flag bytes
  later by ``0x40`` (``0xc0`` in some files) and the u32 FeatureManager id. Inside a record:

  - a driving dimension is a parameter object, laid out like a feature header with id -1:
    CString ``D<n>``, seven zero bytes, ``0x40``, ``ff ff ff ff``, four zero bytes, an empty
    CString (absent in older files), two zero bytes, then the value: a u32
    for a count (followed by five zero bytes and a serial byte) or an f64 in SI units (metres,
    radians; followed by three zero bytes and a serial byte);
  - a sketch (``sgSketch``) holds its points, then its segments, each an entity record that
    starts with a u32 id and the header ``ff ff 1f 00 03 ff*8 00 00 80 bf`` (see
    :func:`decode_sketch`), its relations, and at its end the sketch placement: a row-major
    3x3 rotation and a translation (metres) in model space, omitted for the identity.

* The feature provenance of the part's Parasolid body (``vendor/sldprt/chudware_provenance.js``):
  every face names the feature that made it (``FACE_ID_2001``), with its surface, area and an
  interior point. Feature parameters that the archive does not give directly (an extrusion's
  direction, a pattern's direction, a fillet's edges) are read from the faces each feature made.

Coordinates in the IR follow the COM extractor: sketch entities in sketch-local millimetres,
model points in SolidWorks model millimetres (Y up).

Strict fidelity, as for COM: anything not reconstructed faithfully is an ``unsupported`` entry
naming the feature, and the importer's volume check against the exact body still decides
whether the rebuilt tree replaces it.
"""
from __future__ import annotations

import json
import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from services.sw_import import sw_container as C
from services.sw_import.sw_feature_import import (
    SW_CONSTRAINT, SWConstraint, SWDim, SWEntity, SWFeature, SWPart, SWUnsupported,
    _classify_principal,
)

MM = 1000.0
_RF_RE = re.compile(r"Contents/Config-(\d+)-ResolvedFeatures")
_ENT_HDR = re.compile(rb"\xff\xff[\x01-\x3f]\x00[\x01-\x0f].{8}\x00\x00\x80\xbf", re.S)
_PARAM_HEAD = b"\x00" * 7 + b"\x40\xff\xff\xff\xff\x00\x00\x00\x00"
# then an empty CString and two zero bytes, or (older files) just the two zero bytes
_PARAM_TAILS = (b"\xff\xfe\xff\x00\x00\x00", b"\x00\x00")


# ---------------------------------------------------------------------------
# Archive primitives
# ---------------------------------------------------------------------------
def cstring(name: str) -> bytes:
    """An MFC Unicode CString as SolidWorks archives it."""
    n = len(name)
    head = bytes([n]) if n < 0xFF else b"\xff" + struct.pack("<H", n)
    return b"\xff\xfe\xff" + head + name.encode("utf-16le")


def resolved_features(streams: dict[str, bytes]) -> bytes:
    """The ResolvedFeatures archive of the lowest-numbered configuration (Config-0 when present)."""
    found = sorted((int(m.group(1)), k) for k in streams if (m := _RF_RE.fullmatch(k)))
    return streams[found[0][1]] if found else b""


@dataclass
class FeatureRecord:
    kw: C.KwNode
    start: int          # offset of the name CString in ResolvedFeatures
    end: int = 0        # start of the next located record (exclusive)

    @property
    def name(self) -> str:
        return self.kw.name


def locate_features(rf: bytes, kw: list[C.KwNode]) -> list[FeatureRecord]:
    """Every KeyWords node found in ResolvedFeatures, in archive (= FeatureManager) order."""
    out = []
    for k in kw:
        if not k.name:
            continue
        pat = cstring(k.name)
        idb = struct.pack("<I", k.id & 0xFFFFFFFF)
        p = rf.find(pat)
        while p >= 0:
            q = p + len(pat)
            # seven flag bytes, a marker byte (0x40; 0xc0 in some files), then the u32 id
            if rf[q + 7] in (0x40, 0xC0) and rf[q + 8:q + 12] == idb:
                out.append(FeatureRecord(k, p))
                break
            p = rf.find(pat, p + 1)
    out.sort(key=lambda r: r.start)
    for a, b in zip(out, out[1:]):
        a.end = b.start
    if out:
        out[-1].end = len(rf)
    return out


def parameters(region: bytes) -> dict[str, float | int]:
    """The driving dimensions of one feature record: {"D1": value, ...} in SI units / counts."""
    out: dict[str, float | int] = {}
    for m in re.finditer(rb"\xff\xfe\xff(.)((?:[A-Za-z0-9_]\x00){1,40})", region, re.S):
        if m.group(1)[0] * 2 != len(m.group(2)):
            continue
        p = m.end()
        if region[p:p + len(_PARAM_HEAD)] != _PARAM_HEAD:
            continue
        p += len(_PARAM_HEAD)
        tail = next((t for t in _PARAM_TAILS if region[p:p + len(t)] == t), None)
        if tail is None:
            continue
        v = p + len(tail)
        if v + 12 > len(region):
            continue
        name = m.group(2).decode("utf-16le")
        if name in out:
            continue
        if region[v + 4:v + 9] == b"\x00" * 5 and region[v + 9] != 0:
            out[name] = struct.unpack_from("<i", region, v)[0]
        else:
            out[name] = struct.unpack_from("<d", region, v)[0]
    return out


# ---------------------------------------------------------------------------
# Sketches
# ---------------------------------------------------------------------------
# An sgSketch lists its points, then its segments (lines, then arcs, ...), then its relations.
# Every entity record is a u32 id followed by ``_ENT_HDR`` (``ff ff <1f|07> 00 <1|3>``, 8 bytes,
# mostly ``ff``, then ``00 00 80 bf``); relative to that header:
#   +31  ``00 00 80 bf`` again
#   +35  u16  ``00 00``, or a class tag: the entity is tied to an outside one (``sgExtEnt_c``)
#   +37  u8   flags: 0x08 = construction geometry
#   base = +64 (SolidWorks 2016+) or +56 (older records, without one 8-byte field), then
#   point: u16 flags (0x10 set: 0x12, 0x1a, 0x1e, ...), f64 x, f64 y (metres, sketch-local)
#   line:  u16 start point, u16 end point, u16, u16 0, f64 +-1.0, ...
#   arc:   as a line, then u32 direction (1 ccw, -1 cw), u16 centre point, 4 x ``fe ff ff ff``
# Point and segment references are indices into the sketch's point / per-type segment lists.
_ARC_MARK = b"\xfe\xff\xff\xff" * 4


@dataclass
class _Ent:
    sw_id: int
    off: int            # offset of the entity header in the sketch region
    kind: str           # point | line | arc | other
    construction: bool
    xy: Optional[tuple] = None          # point, metres
    ends: tuple = ()                    # segment: (start, end[, centre]) point indices
    ccw: bool = True
    ext_ref: Optional[str] = None       # point: the external entity it is tied to
    hidden: bool = False                # an internal helper SolidWorks does not list


def _layout_base(region: bytes, offs: list[int]) -> int:
    for base in (64, 56):
        if any(_is_point(region, p, base) and (base == 56 or region[p + 56:p + 58] == b"\0\0")
               for p in offs):
            return base
    return 64


def _is_point(region: bytes, p: int, base: int) -> bool:
    if p + base + 18 > len(region) or not region[p + base] & 0x10 or region[p + base + 1] \
            or _is_segment(region, p, base):
        return False
    x, y = struct.unpack_from("<dd", region, p + base + 2)
    return math.isfinite(x) and math.isfinite(y) and abs(x) < 1e4 and abs(y) < 1e4


def _is_segment(region: bytes, p: int, base: int) -> bool:
    if p + base + 16 > len(region):
        return False
    flag, zero = struct.unpack_from("<HH", region, p + base + 4)
    return flag in (0, 1) and zero == 0 and \
        abs(struct.unpack_from("<d", region, p + base + 8)[0]) == 1.0


def _entities(region: bytes) -> list[_Ent]:
    offs = [m.start() for m in _ENT_HDR.finditer(region)
            if m.start() >= 4 and m.start() + 80 <= len(region)
            and region[m.start() + 31:m.start() + 35] == b"\x00\x00\x80\xbf"]
    base = _layout_base(region, offs)
    out = []
    for i, p in enumerate(offs):
        sw_id = struct.unpack_from("<I", region, p - 4)[0]
        nxt = offs[i + 1] if i + 1 < len(offs) else len(region)
        if region[p + 36] & 0x80:
            # tied to an outside entity, named in a CString such as ``Point1@Origin``
            m = re.search(rb"\xff\xfe\xff(.)((?:[\x20-\x7e]\x00){1,80})", region[p + 35:nxt])
            ext = m.group(2).decode("utf-16le") if m and m.group(1)[0] * 2 == len(m.group(2)) \
                else "?"
            if _is_point(region, p, base):
                out.append(_Ent(sw_id, p, "point", False,
                                xy=struct.unpack_from("<dd", region, p + base + 2), ext_ref=ext))
            else:
                kind = "point" if struct.unpack_from("<H", region, p + 29)[0] == 0 else "other"
                out.append(_Ent(sw_id, p, kind, False, ext_ref=ext))
            continue
        cons, hidden = bool(region[p + 37] & 0x08), bool(region[p + 37] & 0x01)
        if _is_point(region, p, base):
            out.append(_Ent(sw_id, p, "point", cons, hidden=hidden,
                            xy=struct.unpack_from("<dd", region, p + base + 2)))
        elif _is_segment(region, p, base):
            s, t = struct.unpack_from("<HH", region, p + base)
            if s == t and region[p + base + 22:p + base + 38] != _ARC_MARK:
                out.append(_Ent(sw_id, p, "skip", cons))       # sketch text and the like
            elif region[p + base + 22:p + base + 38] == _ARC_MARK:
                d, c = struct.unpack_from("<iH", region, p + base + 16)
                out.append(_Ent(sw_id, p, "arc", cons, ends=(s, t, c), ccw=d > 0,
                                hidden=hidden))
            else:
                out.append(_Ent(sw_id, p, "line", cons, ends=(s, t), hidden=hidden))
        else:
            seg = struct.unpack_from("<H", region, p + 29)[0] == 1
            out.append(_Ent(sw_id, p, "other" if seg else "skip", cons, hidden=hidden))
    # the point list comes first: a record before the first segment is a point even when its
    # coordinates are not where they usually are (indices into the list must stay aligned)
    first_seg = next((i for i, e in enumerate(out) if e.kind in ("line", "arc")), len(out))
    for e in out[:first_seg]:
        e.kind = "point"
        if e.xy is None and e.ext_ref is None:
            x, y = struct.unpack_from("<dd", region, e.off + base + 2)
            if math.isfinite(x) and math.isfinite(y) and abs(x) < 1e4 and abs(y) < 1e4:
                e.xy = (x, y)
    for e in out[first_seg:]:       # after the segments: relation and dimension helpers
        if e.kind == "point":
            e.kind = "skip"
    # Which segments SolidWorks lists: those in the profile (u16 +29 == 1) and construction
    # geometry (flag 0x08). Flag 0x01, no id (-1), or end points outside the sketch's point
    # list mark internal helpers: hidden copies of outside edges that relations use.
    for e in out[first_seg:]:
        if e.kind not in ("line", "arc"):
            continue
        e.hidden = e.hidden or e.sw_id == 0xFFFFFFFF or any(i >= first_seg for i in e.ends) \
            or not (struct.unpack_from("<H", region, e.off + 29)[0] == 1 or e.construction)
    return out


_ONE = struct.pack("<d", 1.0)
_PLANE_BOX = struct.pack("<4d", -1.0, 1.0, 1.0, -1.0)


def _orthonormal(R) -> bool:
    rows = [R[0:3], R[3:6], R[6:9]]
    return all(math.isfinite(x) for x in R) and \
        all(abs(sum(a * a for a in r) - 1) < 1e-9 for r in rows) and \
        all(abs(sum(a * b for a, b in zip(rows[i], rows[j]))) < 1e-9
            for i, j in ((0, 1), (0, 2), (1, 2)))


def _sketch_transform(region: bytes):
    """(rot 3x3 row-major, trans m) of the sketch placement, or None for the identity.

    Both describe the model-to-sketch transform as SolidWorks' MathTransform does (row vectors:
    sketch = model . rot + trans; column j of rot is sketch axis j in model space). SolidWorks
    2016+ stores it near the end of the sketch: a ``01`` byte, the 12 doubles, a scale of 1.0.
    Older sketches on a face or an offset plane keep only the plane: after the box
    ``-1 1 1 -1``, a point on it and its normal; the sketch origin is then the model origin's
    projection, the x axis Y x n (X when n is along Y) and the y axis n x x, as in SolidWorks'
    default planes."""
    lo = max(1, len(region) - 400)
    for p in range(len(region) - 104, lo - 1, -1):
        if region[p - 1] != 1 or region[p + 96:p + 104] != _ONE:
            continue
        v = struct.unpack_from("<12d", region, p)
        if _orthonormal(v[:9]) and all(math.isfinite(t) and abs(t) < 100 for t in v[9:]):
            return list(v[:9]), list(v[9:])
    p = region.rfind(_PLANE_BOX)
    if p < 0 or p + 80 > len(region):
        return None
    o = struct.unpack_from("<3d", region, p + 32)
    n = struct.unpack_from("<3d", region, p + 56)
    if not all(math.isfinite(c) for c in o + n) or abs(sum(c * c for c in n) - 1) > 1e-9:
        return None
    if abs(n[1]) > 1 - 1e-12:
        x = (1.0, 0.0, 0.0)
    else:
        x = (n[2], 0.0, -n[0])                       # Y x n
        s = math.hypot(x[0], x[2])
        x = (x[0] / s, 0.0, x[2] / s)
    y = (n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0])
    rot = [x[0], y[0], n[0], x[1], y[1], n[1], x[2], y[2], n[2]]
    return rot, [0.0, 0.0, -sum(a * b for a, b in zip(o, n))]


def _r6(v: float) -> float:
    return round(v, 6)


def decode_sketch(rec: FeatureRecord, region: bytes,
                  tags: Optional[dict] = None) -> tuple[SWFeature, list[str]]:
    """A sketch feature's plane, entities and relations, in the COM extractor's IR shape.

    Segments are listed as SolidWorks' ``GetSketchSegments`` lists them (arcs, then lines,
    then the rest); a point shared by several segments is named after the last of them."""
    f = SWFeature(rec.name, "ProfileFeature", "sketch")
    problems: list[str] = []
    tr = _sketch_transform(region)
    rot, trans = (tr if tr else ([1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0], [0.0, 0.0, 0.0]))
    rot = [0.0 if abs(x) < 1e-15 else float(x) for x in rot]
    trans = [0.0 if abs(t) < 1e-15 else float(t) for t in trans]
    f.plane = {"sel_type": None, "principal": _classify_principal(rot),
               "rot": rot, "trans_mm": [t * MM for t in trans]}
    pts, lists = _sketch_lists(region)
    pxy = [(e.xy[0] * MM, e.xy[1] * MM) if e.xy else None for e in pts]
    order = [e for e in lists["arc"] + lists["line"] + lists["other"] if not e.hidden]
    seg_name: dict[tuple[str, int], str] = {}
    handle_of_point: dict[int, str] = {}

    def pt(i):
        return [_r6(pxy[i][0]), _r6(pxy[i][1])]

    for n, e in enumerate(order):
        eid = f"e{n}"
        seg_name[(e.kind, lists[e.kind].index(e))] = eid
        if e.kind == "other" or any(i >= len(pts) or pxy[i] is None for i in e.ends):
            problems.append(f"segment {eid}: geometry not decoded")
            continue
        if e.kind == "line":
            a, b = e.ends
            f.entities.append(SWEntity(eid, "line", e.construction, {"p1": pt(a), "p2": pt(b)}))
            handles = [(a, "p1"), (b, "p2")]
        else:
            s, t, c = e.ends
            (cx, cy), (sx, sy), (tx, ty) = pxy[c], pxy[s], pxy[t]
            r = _r6(math.hypot(sx - cx, sy - cy))
            if s == t:
                f.entities.append(SWEntity(eid, "circle", e.construction,
                                           {"center": pt(c), "radius": r}))
                handles = [(c, "center")]
            else:
                f.entities.append(SWEntity(eid, "arc", e.construction, {
                    "center": pt(c), "radius": r,
                    "start": round(math.degrees(math.atan2(sy - cy, sx - cx)), 4) % 360.0,
                    "end": round(math.degrees(math.atan2(ty - cy, tx - cx)), 4) % 360.0,
                    "ccw": e.ccw}))
                handles = [(c, "center"), (s, "start"), (t, "end")]
        for i, sub in handles:
            handle_of_point[i] = f"{eid}.{sub}"
    tag_kind = handle_table([region]) if tags is None else tags
    f.constraints = _relations(region, tag_kind, seg_name, handle_of_point)
    f.params["native"] = {"points": len(pts), "segments": len(order),
                          "external_refs": sorted({e.ext_ref for e in pts if e.ext_ref})}
    return f, problems


# A handle: a class tag (new-class definition ``ff ff <schema u16> <len u16> <name>`` or the
# back-reference ``0x8000|index``), u16 list index, ``ff ff ff ff``, ``00 00 00 00``.
_HANDLE_CLASS = {"sgPointHandle": "point", "sgLineHandle": "line", "sgArcHandle": "arc"}


def _read_handle(region: bytes, q: int):
    """(class name or tag, list index, next offset) or None."""
    if region[q:q + 2] == b"\xff\xff":
        n = struct.unpack_from("<H", region, q + 4)[0]
        cls = region[q + 6:q + 6 + n].decode("latin-1", "replace")
        q += 6 + n
    elif q + 2 <= len(region) and region[q + 1] & 0x80:
        cls = struct.unpack_from("<H", region, q)[0]
        q += 2
    else:
        return None
    if region[q + 2:q + 10] != b"\xff\xff\xff\xff\x00\x00\x00\x00":
        return None
    return cls, struct.unpack_from("<H", region, q)[0], q + 10


def _sketch_lists(region: bytes):
    ents = _entities(region)
    return ([e for e in ents if e.kind == "point"],
            {k: [e for e in ents if e.kind == k] for k in ("line", "arc", "other")})


def handle_table(sketch_regions) -> dict:
    """How each handle class (tag or name) of a file resolves: {cls: (kind, k)}.

    Class tags are file-wide archive indices, so they are learnt from the data: a point record
    lists handles to the segments that use the point. For each such handle, the segment of the
    line (or arc) list that has the point as an end fixes the class's kind and the offset k
    between the handle's index and the segment's list position (lines count from 1, arcs from
    0). Classes not seen there (point handles) resolve as points, k = 0."""
    votes: dict = {}
    for region in sketch_regions:
        _tag_votes(region, *_sketch_lists(region), votes)
    return {cls: max(v, key=v.get) for cls, v in votes.items()}


def _tag_votes(region: bytes, pts: list[_Ent], lists: dict, votes: dict) -> None:
    seg_off = min((e.off for k in lists for e in lists[k]), default=len(region))
    bounds = [e.off for e in pts] + [seg_off]
    for i, e in enumerate(pts):
        q = e.off
        while True:
            q = region.find(b"\xff\xff\xff\xff\x00\x00\x00\x00", q + 1, bounds[i + 1])
            if q < 0:
                break
            for back in range(4, 64):
                h = _read_handle(region, q - back)
                if h and h[2] == q + 8:
                    cls, idx, _ = h
                    for kind in ("line", "arc"):
                        for j, s in enumerate(lists[kind]):
                            if i in s.ends[:2]:
                                key = (kind, idx - j)
                                votes.setdefault(cls, {}).setdefault(key, 0)
                                votes[cls][key] += 1
                    break


def _resolve_class(cls, tag_kind: dict) -> tuple[str, int]:
    if cls in tag_kind:
        return tag_kind[cls]
    kind = _HANDLE_CLASS.get(cls, "point") if isinstance(cls, str) else "point"
    same = [k for kd, k in tag_kind.values() if kd == kind]
    return kind, (same[0] if same else {"line": 1}.get(kind, 0))


# u32 relation type, then ``02 00 00 00 00 00`` and a tail: ``fe ff 00 00`` (a geometric
# relation; older files put two more zero bytes first) or ``00 00 00 00`` (a dimension's)
_REL_HEAD = b"\x02\x00\x00\x00\x00\x00"
_REL_TAILS = (b"\x00\x00\xfe\xff\x00\x00", b"\xfe\xff\x00\x00", b"\x00\x00\x00\x00")


def _relations(region: bytes, tag_kind: dict, seg_name: dict,
               handle_of_point: dict[int, str]) -> list[SWConstraint]:
    """Geometric relations: u32 swConstraintType_e, an anchor, then the operand handles.

    Operands resolve as the COM extractor resolves them: a segment to ``e<n>``, a point to the
    last segment end it is (``e<n>.p1``); a point no segment uses (the origin, a sketch point) is
    dropped, and a relation left without operands is dropped."""
    out = []
    p = region.find(_REL_HEAD, 4)
    while p >= 0:
        here, p = p, region.find(_REL_HEAD, p + 1)
        q = next((here + 6 + len(t) for t in _REL_TAILS
                  if region.startswith(t, here + 6) and _read_handle(region, here + 6 + len(t))),
                 None)
        if q is None:
            continue
        code = struct.unpack_from("<I", region, here - 4)[0]
        ctype = SW_CONSTRAINT.get(code)
        refs: list[str] = []
        n_ops = 0
        while n_ops < 8:
            h = _read_handle(region, q)
            if h is None:
                break
            cls, idx, q = h
            n_ops += 1
            kind, k = _resolve_class(cls, tag_kind)
            ref = handle_of_point.get(idx) if kind == "point" else seg_name.get((kind, idx - k))
            if ref:
                refs.append(ref)
        if ctype and refs:
            out.append(SWConstraint(ctype, refs, None, code))
    return out


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------
def load_provenance(path_or_dict) -> Optional[dict]:
    if path_or_dict is None:
        return None
    if isinstance(path_or_dict, dict):
        return path_or_dict
    try:
        return json.loads(Path(path_or_dict).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def faces_of(prov: Optional[dict], feature_id: int, outermost_only: bool = True) -> list[dict]:
    if not prov:
        return []
    out = []
    for f in prov.get("faces", []):
        recs = f.get("records") or []
        if not recs:
            continue
        if (recs[0]["feature"] == feature_id) if outermost_only else \
                any(r["feature"] == feature_id for r in recs):
            out.append(f)
    return out


# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------
# KeyWords (tag, Type) -> (COM type name, IR kind)
_KW_KIND = {
    ("Sketch", ""): ("ProfileFeature", "sketch"),
    ("Sketch", "Sketch"): ("ProfileFeature", "sketch"),
    ("Feature", "Plane"): ("RefPlane", "plane"),
    ("Feature", "Axis"): ("RefAxis", "axis"),
    ("Extrusion", "Boss-Extrude"): ("Extrusion", "extrude"),
    ("Extrusion", "Cut-Extrude"): ("ICE", "cut"),
    ("Cut", "Cut-Extrude"): ("ICE", "cut"),
    ("Feature", "Revolve"): ("Revolution", "revolve"),
    ("Feature", "Cut-Revolve"): ("RevCut", "revolve"),
    ("Feature", "Fillet"): ("Fillet", "fillet"),
    ("Feature", "Chamfer"): ("Chamfer", "chamfer"),
    ("Feature", "Shell"): ("Shell", "shell"),
    ("Feature", "LPattern"): ("LPattern", "linear_pattern"),
    ("Feature", "CirPattern"): ("CirPattern", "circular_pattern"),
    ("Feature", "Mirror"): ("MirrorPattern", "mirror"),
    ("Feature", "Loft"): ("Blend", "loft"),
}


def _kind_of(k: C.KwNode) -> tuple[str, Optional[str]]:
    t = (k.tag, k.type)
    if t in _KW_KIND:
        return _KW_KIND[t]
    if k.tag == "Extrusion" and not k.type:
        # A cut-extrude a sketch was dissected from (KeyWords omits its Type).
        return ("ICE", "cut") if k.attrs.get("DissectableRoot") == "true" else ("Extrusion", "extrude")
    return (k.type or k.tag, None)


def extract_part_native(path: str, provenance=None) -> SWPart:
    """The feature tree of a SolidWorks part, read from the file (no SolidWorks needed)."""
    streams = C.read_streams(path)
    kw = C.keywords(streams)
    rf = resolved_features(streams)
    prov = load_provenance(provenance)
    part = SWPart(name=Path(path).stem, path=str(path), is_assembly=False)
    if not kw or not rf:
        part.unsupported.append(SWUnsupported(
            part.name, "Part", "no feature tree in this file (pre-2015 part or not a SolidWorks "
                               "part); import its exact body instead"))
        return part
    recs = locate_features(rf, kw)
    tags = handle_table(rf[r.start:r.end] for r in recs if _kind_of(r.kw)[1] == "sketch")
    for rec in recs:
        k = rec.kw
        if k.type in C.HOUSEKEEPING_TYPES or k.type == "Origin" or k.tag in ("Keywords",
                                                                              "Configuration"):
            continue
        sw_type, kind = _kind_of(k)
        region = rf[rec.start:rec.end]
        if kind is None:
            part.unsupported.append(SWUnsupported(
                k.name, sw_type, f"SolidWorks feature type {sw_type!r} is not read natively yet"))
            continue
        try:
            f = _extract(kind, sw_type, rec, region, part, prov, tags)
        except Exception as exc:  # noqa: BLE001 — one unreadable record must not hide the rest
            part.unsupported.append(SWUnsupported(k.name, sw_type, f"native read error: {exc}"))
            continue
        if f is not None:
            part.features.append(f)
            part.by_name[f.sw_name] = f
    return part


def _dims(params: dict) -> list[SWDim]:
    return [SWDim(n, round(v * MM, 6) if isinstance(v, float) else v)
            for n, v in params.items()]


def _extract(kind, sw_type, rec, region, part, prov, tags=None) -> Optional[SWFeature]:
    name, fid = rec.name, rec.kw.id
    params = parameters(region)
    if kind == "plane":
        return SWFeature(name, sw_type, "plane")
    if kind == "axis":
        part.unsupported.append(SWUnsupported(
            name, sw_type, "reference axis reconstruction not implemented yet"))
        return SWFeature(name, sw_type, kind)
    if kind == "sketch":
        f, problems = decode_sketch(rec, region, tags)
        for msg in problems:
            part.unsupported.append(SWUnsupported(name, sw_type, msg))
        return f
    if kind in ("extrude", "cut"):
        return _extrude(name, sw_type, kind, fid, params, part, prov)
    part.unsupported.append(SWUnsupported(
        name, sw_type, f"native {kind} reconstruction not implemented yet"))
    return SWFeature(name, sw_type, kind, dims=_dims(params))


def _extrude(name, sw_type, kind, fid, params, part, prov) -> SWFeature:
    f = SWFeature(name, sw_type, kind, dims=_dims(params))
    d1 = params.get("D1")
    if isinstance(d1, float) and d1 > 0:
        f.params.update({"end": "blind", "depth": round(d1 * MM, 6), "reversed": False})
    else:
        f.params.update({"end": "through_all", "reversed": False})
    return f
