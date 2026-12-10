"""Translate a SolidWorks feature IR (:mod:`services.sw_import.sw_feature_import`) into Chudware's native
``add_features`` op list, so an imported SolidWorks part lands as an *editable* feature tree.

Strict-fidelity contract: every feature this can rebuild is emitted as real ops; every feature it
cannot is appended to ``unsupported`` (carried over from extraction + anything found here) so the
caller can refuse the import with a precise punch-list. We never silently approximate.

Geometry addressing:
  * SolidWorks parts are Y-up; Chudware is Z-up. A sketch's plane is classified upstream into a
    principal orientation ('top'/'front'/'right'), mapped here to ``plane.top``/``plane.front``/
    ``plane.right``. A parallel offset plane (e.g. a loft section's RefPlane) is folded into the
    sketch's ``refs.offset``. Tilted / non-principal planes are reported unsupported.
  * A sketch built on a model FACE is emitted as a face query (``{"of":"face","side":...}``).
"""

from __future__ import annotations

import math

from typing import Any, Optional

from services.sw_import.sw_feature_import import (
    SWComponent, SWFeature, SWPart, SWUnsupported, extract_part)

_PRINCIPAL_PLANE = {"top": "plane.top", "front": "plane.front", "right": "plane.right"}
# In-plane 2D basis (eU, eV) and plane normal in ENGINE coords for each principal sketch plane —
# validated against SolidWorks center-of-mass on asymmetric parts (SW Y-up -> engine Z-up).
#   top:   (u,v) -> (u, v, 0)   front: (u,v) -> (u, 0, v)   right: (u,v) -> (0, u, v)
_PLANE_BASIS = {
    "top":   ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "front": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0)),
    "right": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
}




def _T(p):
    """SolidWorks model coords (mm) -> engine world coords (mm). SW Y-up -> engine Z-up."""
    return [round(p[0], 6), round(-p[2], 6), round(p[1], 6)]


def _near_edges(model_points):
    """A SelList of 'near' edge queries, one per SolidWorks edge point (transformed to engine)."""
    return [{"of": "edge", "near": _T(p), "count": 1} for p in model_points]


# Geometric relations the engine accepts with no driving value (purely positional).
_NONDIM_CONSTRAINTS = {
    "coincident", "horizontal", "vertical", "parallel", "perpendicular", "tangent",
    "collinear", "equal", "concentric", "coradial", "midpoint", "symmetric", "fix", "point_on",
}
# Dimensional constraints carry a driving value; linking a SolidWorks display-dimension to the exact
# constraint it drives is not done yet, so these are dropped (geometry is still exact from coords)
# and reported as a per-sketch limitation.
_DIM_CONSTRAINTS = {"distance", "angle", "radius", "diameter"}
# Minimum sketch-entity operands each geometric relation needs to be valid in the engine.
_CONSTRAINT_MIN_REFS = {
    "coincident": 2, "parallel": 2, "perpendicular": 2, "tangent": 2, "collinear": 2,
    "equal": 2, "concentric": 2, "coradial": 2, "midpoint": 2, "symmetric": 3, "point_on": 2,
    "horizontal": 1, "vertical": 1, "fix": 1,
}


def _relation_holds(typ: str, operands: list, ents: dict) -> Optional[bool]:
    """Whether the sketch's exact coordinates satisfy a read relation; None when not checked.

    SolidWorks saves a solved sketch, so every relation holds on its coordinates: one that does
    not names the wrong operands and would drive the rebuilt sketch somewhere else."""
    def point(r):
        name, _, field = r.partition(".")
        e = ents.get(name)
        if e is None:
            return None
        if field in ("p1", "p2") and e["type"] == "arc":
            a = math.radians(e["start" if field == "p1" else "end"])
            return [e["center"][0] + e["radius"] * math.cos(a),
                    e["center"][1] + e["radius"] * math.sin(a)]
        v = e.get(field or "p")
        return v if isinstance(v, list) and len(v) == 2 else None

    def seg(r):
        return None if "." in r else ents.get(r)

    ps, ss = [point(r) for r in operands if "." in r], [seg(r) for r in operands if "." not in r]
    if any(x is None for x in ps + ss):
        return None
    lines = [e for e in ss if e["type"] == "line"]
    rounds = [e for e in ss if e["type"] in ("circle", "arc")]
    if typ == "coradial" and (ps or len(rounds) != 2):
        return False        # the engine's coradial takes two whole arcs/circles
    scale = max([1.0] + [abs(c) for e in ss for k in ("p1", "p2", "center") if k in e
                         for c in e[k]] + [abs(c) for q in ps for c in q])
    tol = 1e-6 * scale + 1e-5

    def d(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])

    def unit(e):
        dx, dy = e["p2"][0] - e["p1"][0], e["p2"][1] - e["p1"][1]
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n

    def off_line(q, e):
        u = unit(e)
        return abs((q[0] - e["p1"][0]) * u[1] - (q[1] - e["p1"][1]) * u[0])

    if typ in ("horizontal", "vertical"):
        k = 1 if typ == "horizontal" else 0
        if len(lines) == 1 and not ps:
            return abs(lines[0]["p1"][k] - lines[0]["p2"][k]) <= tol
        if len(ps) == 2 and not ss:
            return abs(ps[0][k] - ps[1][k]) <= tol
    elif typ in ("parallel", "perpendicular", "collinear") and len(lines) == 2:
        (ax, ay), (bx, by) = unit(lines[0]), unit(lines[1])
        if typ == "perpendicular":
            return abs(ax * bx + ay * by) <= 1e-6
        if abs(ax * by - ay * bx) > 1e-6:
            return False
        return typ == "parallel" or off_line(lines[1]["p1"], lines[0]) <= tol
    elif typ == "midpoint" and len(ps) == 1 and len(lines) == 1:
        e = lines[0]
        return d(ps[0], [(e["p1"][0] + e["p2"][0]) / 2, (e["p1"][1] + e["p2"][1]) / 2]) <= tol
    elif typ in ("coincident", "point_on") and len(ps) == 2 and not ss:
        return d(ps[0], ps[1]) <= tol
    elif typ in ("coincident", "point_on") and len(ps) == 1 and len(ss) == 1:
        if lines:
            return off_line(ps[0], ss[0]) <= tol
        return abs(d(ps[0], ss[0]["center"]) - ss[0]["radius"]) <= tol
    elif typ == "symmetric" and len(ps) == 2 and len(lines) == 1 and len(ss) == 1:
        # The two points mirror each other about the line.
        e, u = lines[0], unit(lines[0])
        mid = [(ps[0][0] + ps[1][0]) / 2, (ps[0][1] + ps[1][1]) / 2]
        along = (ps[1][0] - ps[0][0]) * u[0] + (ps[1][1] - ps[0][1]) * u[1]
        return off_line(mid, e) <= tol and abs(along) <= tol
    elif typ == "tangent" and len(lines) == 1 and len(rounds) == 1:
        return abs(off_line(rounds[0]["center"], lines[0]) - rounds[0]["radius"]) <= tol
    elif typ == "tangent" and len(rounds) == 2:
        c = d(rounds[0]["center"], rounds[1]["center"])
        r0, r1 = rounds[0]["radius"], rounds[1]["radius"]
        return min(abs(c - r0 - r1), abs(c - abs(r0 - r1))) <= tol
    elif typ in ("concentric", "coradial") and len(rounds) == 2:
        return d(rounds[0]["center"], rounds[1]["center"]) <= tol and (
            typ == "concentric" or abs(rounds[0]["radius"] - rounds[1]["radius"]) <= tol)
    elif typ == "equal" and len(ss) == 2 and len(lines) in (0, 2):
        size = [d(e["p1"], e["p2"]) if e["type"] == "line" else e["radius"] for e in ss]
        return abs(size[0] - size[1]) <= tol
    return None


def _entity_dict(e) -> dict:
    # Inline entity for params.entities (self-contained; keeps the IR's stable id e0, e1, …).
    ent: dict[str, Any] = {"id": e.id, "type": e.type, "construction": bool(e.construction)}
    ent.update(e.data)
    return ent


# swDimensionType_e codes for the dims we can link.
_SW_DIM_DIAMETER, _SW_DIM_RADIAL = 6, 5
_SW_DIM_LINEAR = {2, 11, 12, 14, 15}


def _link_dimensions(f: SWFeature, constraints: list) -> tuple[int, int]:
    """Append editable dimensional constraints for the sketch's driving dimensions. Returns
    (linked, unlinked). Diameter/radial dims are matched to a circle/arc by size; linear dims are
    left unlinked (their SW reference entities aren't resolved yet)."""
    linked = unlinked = 0
    for dim in f.dims:
        if dim.dim_type == _SW_DIM_DIAMETER:
            ent = _match_round(f, dim.value / 2.0)
            if ent is not None:
                constraints.append({"id": f"c{len(constraints)}", "type": "diameter",
                                    "refs": [ent.id], "value": {"value": dim.value, "expr": None}})
                linked += 1
                continue
        elif dim.dim_type == _SW_DIM_RADIAL:
            ent = _match_round(f, dim.value)
            if ent is not None:
                constraints.append({"id": f"c{len(constraints)}", "type": "radius",
                                    "refs": [ent.id], "value": {"value": dim.value, "expr": None}})
                linked += 1
                continue
        unlinked += 1
    return linked, unlinked


def _match_round(f: SWFeature, radius: float):
    """The unique circle/arc entity whose radius matches (mm), or None if absent/ambiguous."""
    hits = [e for e in f.entities if e.type in ("circle", "arc")
            and abs(e.data.get("radius", -1) - radius) < 1e-4]
    return hits[0] if len(hits) == 1 else None


def _loops(f: SWFeature) -> Optional[list[list[tuple[float, float]]]]:
    """The sketch's closed contours as polygons (sketch mm), or None when its profile
    entities do not chain into closed loops."""
    segs = []
    for e in f.entities:
        if e.construction or e.type == "point":
            continue
        d = e.data
        if e.type == "circle":
            (cx, cy), r = d["center"], d["radius"]
            segs.append([(cx + r * math.cos(2 * math.pi * k / 64),
                          cy + r * math.sin(2 * math.pi * k / 64)) for k in range(65)])
        elif e.type == "line":
            segs.append([tuple(d["p1"]), tuple(d["p2"])])
        elif e.type == "arc":
            (cx, cy), r = d["center"], d["radius"]
            a0, a1 = math.radians(d["start"]), math.radians(d["end"])
            if d.get("ccw", True):
                sweep = (a1 - a0) % (2 * math.pi)
            else:
                sweep = -((a0 - a1) % (2 * math.pi))
            n = max(2, int(abs(sweep) / (math.pi / 32)) + 1)
            segs.append([(cx + r * math.cos(a0 + sweep * k / n),
                          cy + r * math.sin(a0 + sweep * k / n)) for k in range(n + 1)])
        else:
            return None
    tol = 1e-4
    same = lambda p, q: abs(p[0] - q[0]) < tol and abs(p[1] - q[1]) < tol
    loops = []
    while segs:
        loop = segs.pop(0)
        while not same(loop[0], loop[-1]):
            nxt = next((i for i, s in enumerate(segs) if same(s[0], loop[-1]) or
                        same(s[-1], loop[-1])), None)
            if nxt is None:
                return None
            s = segs.pop(nxt)
            loop += (s if same(s[0], loop[-1]) else s[::-1])[1:]
        loops.append(loop)
    return loops


def _inside(p, poly) -> bool:
    c = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:]):
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < x0 + (p[1] - y0) * (x1 - x0) / (y1 - y0):
            c = not c
    return c


def _region_points(f: SWFeature) -> list[list[float]]:
    """A point inside each region SolidWorks extrudes from a sketch: every contour at an even
    nesting depth, minus the contours directly inside it. Each point is the middle of the widest
    inside stretch of a few horizontal lines across the region; in the engine plane's axes."""
    loops = _loops(f)
    if not loops:
        return [_region_centroid(f)]
    depth = [sum(_inside(l[0], o) for j, o in enumerate(loops) if j != i)
             for i, l in enumerate(loops)]
    pts = []
    for i, outer in enumerate(loops):
        if depth[i] % 2:
            continue
        holes = [l for j, l in enumerate(loops)
                 if depth[j] == depth[i] + 1 and _inside(l[0], outer)]
        ys = [p[1] for p in outer]
        best = None
        for k in range(1, 10):
            y = min(ys) + (max(ys) - min(ys)) * (k / 10 + 0.0123)
            xs = sorted(x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                        for poly in [outer] + holes
                        for (x0, y0), (x1, y1) in zip(poly, poly[1:])
                        if (y0 > y) != (y1 > y))
            for a, b in zip(xs[::2], xs[1::2]):
                if best is None or b - a > best[0]:
                    best = (b - a, [round((a + b) / 2, 6), round(y, 6)])
        if best:
            pts.append(best[1])
    if not pts:
        return [_region_centroid(f)]
    if _principal_offset(f) is None:
        tilted = _tilted_plane(f)
        if tilted:
            pts = [_turn_entity({"type": "point", "p": p}, tilted[2])["p"] for p in pts]
    return pts


def _region_centroid(f: SWFeature) -> list[float]:
    """A point inside the sketch's profile (engine uses it to pick the region to extrude)."""
    pts: list[list[float]] = []
    for e in f.entities:
        if e.construction:
            continue
        if e.type == "circle":
            pts.append(e.data["center"])
        elif e.type == "line":
            pts.append(e.data["p1"]); pts.append(e.data["p2"])
        elif e.type == "arc":
            pts.append(e.data["center"])
        elif e.type == "spline":
            pts.extend(e.data.get("points", []))
    if not pts:
        return [0.0, 0.0]
    c = [round(sum(p[0] for p in pts) / len(pts), 6), round(sum(p[1] for p in pts) / len(pts), 6)]
    if _principal_offset(f) is None:
        tilted = _tilted_plane(f)
        if tilted:
            c = _turn_entity({"type": "point", "p": c}, tilted[2])["p"]
    return c


def _frame(f: SWFeature):
    """(origin, x axis, y axis, normal) of a sketch in SolidWorks model space, or None.
    SolidWorks keeps model -> sketch as row vectors (sketch = model . rot + trans): the sketch
    axes are rot's columns and its origin is -trans . rot^T."""
    rot, tr = (f.plane or {}).get("rot"), (f.plane or {}).get("trans_mm")
    if not rot or len(rot) < 9 or not tr:
        return None
    col = lambda j: [rot[j], rot[3 + j], rot[6 + j]]
    o = [-sum(tr[j] * rot[3 * i + j] for j in range(3)) for i in range(3)]
    return o, col(0), col(1), col(2)


def _principal_offset(f: SWFeature) -> Optional[float]:
    """The signed offset (mm) of a sketch's plane along its principal engine plane's normal,
    when the sketch's axes are exactly that plane's (u, v, normal); else None (the sketch is
    rebuilt on an exact point_normal datum instead)."""
    principal = (f.plane or {}).get("principal")
    fr = _frame(f)
    if principal not in _PLANE_BASIS or fr is None:
        return None
    o, sx, sy, n = fr
    for want, got in zip(_PLANE_BASIS[principal], (sx, sy, n)):
        if any(abs(a - b) > 1e-6 for a, b in zip(want, _dir_T(got))):
            return None
    return sum(a * b for a, b in zip(_T(o), _PLANE_BASIS[principal][2]))


def _sketch_point_engine(f: SWFeature, uv) -> list[float]:
    """A sketch 2D point (mm) in engine world coordinates."""
    o, sx, sy, _ = _frame(f)
    return _T([o[i] + uv[0] * sx[i] + uv[1] * sy[i] for i in range(3)])


def _dir_T(v):
    """A SolidWorks model direction -> engine direction (SW Y-up -> engine Z-up)."""
    return [v[0], -v[2], v[1]]


def _tilted_plane(f: SWFeature):
    """(engine origin, engine normal, turn deg) of a sketch on a non-principal plane.

    SolidWorks keeps model -> sketch as row vectors (sketch = model . rot + trans), so the
    sketch's x/y axes and normal are rot's columns. The engine's point_normal plane takes its
    u axis from world X (Y when the normal is X); `turn` is the angle from that u to the
    sketch's x, which rotates the sketch coordinates into the engine plane's."""
    rot, tr = (f.plane or {}).get("rot"), (f.plane or {}).get("trans_mm")
    if not rot or not tr:
        return None
    col = lambda j: [rot[j], rot[3 + j], rot[6 + j]]
    sx, n = _dir_T(col(0)), _dir_T(col(2))
    o = [-sum(tr[j] * rot[3 * i + j] for j in range(3)) for i in range(3)]
    ln = math.sqrt(sum(x * x for x in n))
    if ln < 1e-9:
        return None
    n = [x / ln for x in n]
    ref = [1.0, 0.0, 0.0] if abs(n[0]) <= 1 - 1e-9 else [0.0, 1.0, 0.0]
    k = sum(a * b for a, b in zip(ref, n))
    u = [ref[i] - k * n[i] for i in range(3)]
    lu = math.sqrt(sum(x * x for x in u))
    u = [x / lu for x in u]
    v = [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]]
    turn = math.degrees(math.atan2(sum(a * b for a, b in zip(sx, v)),
                                   sum(a * b for a, b in zip(sx, u))))
    return _T(o), [round(x, 12) for x in n], round(turn, 9)


def _turn_entity(ent: dict, turn: float) -> dict:
    """A sketch entity with its 2D coordinates rotated by `turn` degrees about the sketch origin."""
    if not turn:
        return ent
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    rp = lambda p: [round(p[0] * c - p[1] * s, 9), round(p[0] * s + p[1] * c, 9)]
    out = dict(ent)
    for key in ("p1", "p2", "center", "point", "p"):
        if isinstance(out.get(key), list) and len(out[key]) == 2:
            out[key] = rp(out[key])
    if isinstance(out.get("points"), list):
        out["points"] = [rp(p) for p in out["points"]]
    for key in ("start", "end"):
        if out.get("type") == "arc" and isinstance(out.get(key), (int, float)):
            out[key] = round((out[key] + turn) % 360.0, 9)
    return out


def _sketch_ops(f: SWFeature, op_index: int,
                unsupported: list[SWUnsupported]) -> tuple[list[dict], int] | None:
    """Build the ops for a sketch. Returns (ops, sketch_index_within_ops) — the sketch op is not
    always ops[0]: an offset datum plane may be emitted first. Returns None if unsupported."""
    plane = f.plane or {}
    principal = plane.get("principal")
    refs: dict[str, Any] = {}
    pre_ops: list[dict] = []

    entities = [_entity_dict(e) for e in f.entities]
    turn = 0.0
    offset = _principal_offset(f)
    if offset is None:
        tilted = _tilted_plane(f)
        if tilted is None:
            unsupported.append(SWUnsupported(
                f.sw_name, f.sw_type, "sketch plane placement could not be read"))
            return None
        origin, normal, turn = tilted
        # The exact datum, then the sketch's own coordinates turned into its (u, v) axes.
        pre_ops.append({
            "op": "add_feature",
            "feature": {"type": "plane", "name": f"{f.sw_name}_Plane",
                        "params": {"method": "point_normal", "origin": origin,
                                   "normal": normal}}})
        refs["plane"] = {"kind": "datum", "feature": f"${op_index}"}
        entities = [_turn_entity(e, turn) for e in entities]
    else:
        # On its principal plane, or an exact offset datum of it (also for a sketch on a model
        # face: the datum is where the face was when the sketch was made).
        off = round(offset, 9)
        if abs(off) > 1e-6:
            # Rebuild the SolidWorks offset RefPlane as a real datum, then sketch on it.
            pre_ops.append({
                "op": "add_feature",
                "feature": {"type": "plane", "name": f"{f.sw_name}_Plane",
                            "params": {"method": "offset", "offset": {"value": off, "expr": None}},
                            "refs": {"base": _PRINCIPAL_PLANE[principal]}}})
            refs["plane"] = {"kind": "datum", "feature": f"${op_index}"}
        else:
            refs["plane"] = _PRINCIPAL_PLANE[principal]

    if any(e.type not in ("line", "circle", "arc", "spline", "point") for e in f.entities):
        bad = sorted({e.type for e in f.entities
                      if e.type not in ("line", "circle", "arc", "spline", "point")})
        unsupported.append(SWUnsupported(f.sw_name, f.sw_type,
                                         f"sketch has unsupported entity types: {bad}"))
        return None
    if f.params.get("seg_errors"):
        for r in f.params["seg_errors"]:
            unsupported.append(SWUnsupported(f.sw_name, f.sw_type, r))
        return None

    sketch_idx = op_index + len(pre_ops)
    constraints = []
    quarter = round(turn / 90.0)
    axis_kept = abs(turn - 90.0 * quarter) < 1e-6
    dropped_axis = misread = 0
    by_id = {e["id"]: e for e in entities}
    for c in f.constraints:
        # Engine constraints need their full operand set; SW relations that referenced model
        # geometry (edges/faces) lose an operand here, so keep only fully-mapped ones.
        need = _CONSTRAINT_MIN_REFS.get(c.type, 1)
        if c.type in _NONDIM_CONSTRAINTS and len(c.refs) >= need:
            typ = c.type
            if typ in ("horizontal", "vertical") and turn:
                # Turned sketch axes: a quarter turn swaps them, any other angle has no match.
                if not axis_kept:
                    dropped_axis += 1
                    continue
                if quarter % 2:
                    typ = "vertical" if typ == "horizontal" else "horizontal"
            operands = list(c.refs)
            if typ == "coincident" and sum("." not in r for r in operands) == 1:
                # SolidWorks' point-on-curve coincident; the engine's coincident joins two
                # points, its point_on takes the point, then the curve.
                typ = "point_on"
            if typ in ("midpoint", "point_on"):
                # The engine takes the point handle first, then the line or arc.
                operands.sort(key=lambda r: "." not in r)
            if _relation_holds(typ, operands, by_id) is False:
                misread += 1
                continue
            constraints.append({"id": f"c{len(constraints)}", "type": typ, "refs": operands})
    if dropped_axis:
        unsupported.append(SWUnsupported(
            f.sw_name, f.sw_type, f"{dropped_axis} horizontal/vertical relation(s) dropped: the "
            "sketch's axes are turned against its rebuilt plane's", severity="degraded"))
    if misread:
        unsupported.append(SWUnsupported(
            f.sw_name, f.sw_type, f"{misread} relation(s) dropped: read with operands the "
            "sketch's own coordinates do not satisfy", severity="degraded"))
    # DRIVING DIMENSIONS -> editable dimensional constraints. Diameter/radial dims are linked to
    # their circle/arc by value-matching (robust when sizes are distinct); linear dims aren't linked
    # yet (need the SW reference entities) and are reported degraded.
    linked, unlinked = _link_dimensions(f, constraints)
    if unlinked:
        unsupported.append(SWUnsupported(
            f.sw_name, f.sw_type,
            f"{unlinked} driving dimension(s) not linked (geometry is exact; the dim is just not "
            "re-editable as a parameter — linear/positional dims pending)",
            severity="degraded"))
    ops: list[dict] = list(pre_ops)
    ops.append({
        "op": "add_feature",
        "feature": {"type": "sketch", "name": f.sw_name,
                    "params": {"entities": entities,
                               "constraints": constraints}, "refs": refs},
    })
    return ops, (sketch_idx - op_index)


def translate(part: SWPart) -> dict:
    """IR -> {"ops": [...], "unsupported": [...]}.

    ``unsupported`` aggregates extraction-time gaps and translation-time gaps. The caller should
    refuse the import (and surface the BLOCKING ones)."""
    if part.is_assembly:
        return _translate_assembly(part)
    ops, feat_unsup = _translate_part_features(part)
    return {"ops": ops, "unsupported": list(part.unsupported) + feat_unsup}


def _translate_part_features(part: SWPart) -> tuple[list[dict], list[SWUnsupported]]:
    """Build the ops for ONE part's feature tree (op indices start at 0). Returns (ops, unsupported
    found while translating). For assemblies each component part is built into its OWN document, so
    these $-refs stay self-contained (no cross-component offsetting needed)."""
    ops: list[dict] = []
    unsupported: list[SWUnsupported] = []
    # op index of the sketch feature, by SolidWorks sketch name, for profile/section references.
    sketch_op_index: dict[str, int] = {}
    # The op indices EVERY reconstructed feature became (one SolidWorks feature can become
    # several engine features), for pattern/mirror seed references.
    feature_ops: dict[str, list[int]] = {}
    # Fillet/chamfer ops by op index -> their SolidWorks model edge points: the engine's mirror
    # copies solid tool bodies only, so a mirrored dress-up is redone at the reflected edges.
    dressup_points: dict[int, list] = {}

    def _record(name, count=1):
        feature_ops[name] = list(range(len(ops) - count, len(ops)))

    def _seed_refs(seed_names):
        """Engine FeatList refs ($-ops) for a pattern/mirror's seed feature names; None if any
        seed wasn't reconstructed."""
        if any(nm not in feature_ops for nm in seed_names):
            return None
        # In history order: a copied cut must come after the copied boss it cuts.
        return [f"${i}" for i in sorted(i for nm in seed_names for i in feature_ops[nm])]

    def _per_seed(typ, name, params, refs, seeds):
        """One engine feature per seed: the engine's pattern and mirror copy a single seed."""
        for k, seed in enumerate(seeds):
            ops.append({"op": "add_feature",
                        "feature": {"type": typ, "name": name if k == 0 else f"{name} ({k + 1})",
                                    "params": params, "refs": {**refs, "features": [seed]}}})
        _record(name, len(seeds))

    for f in part.features:
        if f.kind == "sketch":
            base = len(ops)
            result = _sketch_ops(f, base, unsupported)
            if result is None:
                continue
            sk_ops, sketch_local = result
            sketch_op_index[f.sw_name] = base + sketch_local
            feature_ops[f.sw_name] = [base + sketch_local]
            ops += sk_ops

        elif f.kind in ("extrude", "cut"):
            # The sketch consumed by this extrude is the most recent un-consumed sketch before it.
            src = _last_sketch_before(part, f)
            if src is None or src not in sketch_op_index:
                unsupported.append(SWUnsupported(
                    f.sw_name, f.sw_type, "could not resolve the sketch this extrude consumes"))
                continue
            end = f.params.get("end")
            if end is None:
                continue  # already recorded unsupported during extraction
            mode = "cut" if f.kind == "cut" else "boss"
            params: dict[str, Any] = {"mode": mode, "end": end}
            if "depth" in f.params:
                params["depth"] = {"value": f.params["depth"], "expr": None}
            if f.params.get("draft_deg"):
                params["draft"] = {"value": f.params["draft_deg"], "expr": None}
                params["draft_outward"] = bool(f.params.get("draft_outward"))
            if "start_offset" in f.params:
                params["start"] = "offset"
                params["start_offset"] = {"value": f.params["start_offset"], "expr": None}
            if end != "mid_plane":
                # SolidWorks extrudes a boss along the sketch normal and a cut against it
                # (into the part), ReverseDirection flipping either; the engine goes along the
                # normal unless `flip`.
                params["flip"] = bool(f.params.get("reversed")) != (mode == "cut")
            if end == "through_all":
                # SolidWorks' Through All goes one way unless "Through All - Both"
                params["one_sided"] = not f.params.get("both_ways")
            if f.params.get("closed_open_profile"):
                unsupported.append(SWUnsupported(
                    src, "ProfileFeature", f"its open profile is closed around the side "
                    f"{f.sw_name} removes (lines added past the part)", severity="degraded"))
            if part.by_name[src].params.get("text") and not _loops(part.by_name[src]):
                unsupported.append(SWUnsupported(
                    f.sw_name, f.sw_type, f"its profile {src} is sketch text, whose letter "
                    f"outlines the file does not store (they come from the font)"))
                continue
            profile = [{"kind": "region", "sketch": f"${sketch_op_index[src]}", "centroid": c,
                        "hint_index": 0} for c in _region_points(part.by_name[src])]
            ops.append({"op": "add_feature",
                        "feature": {"type": "extrude", "name": f.sw_name,
                                    "params": params, "refs": {"profile": profile}}})
            if f.params.get("no_faces"):
                ops[-1]["sw_optional"] = f.sw_type  # suppressed unless the part needs it
            _record(f.sw_name)

        elif f.kind == "revolve":
            src = _last_sketch_before(part, f)
            if src is None or src not in sketch_op_index:
                unsupported.append(SWUnsupported(
                    f.sw_name, f.sw_type, "could not resolve the sketch this revolve consumes"))
                continue
            sketch = part.by_name[src]
            axis = _revolve_axis(sketch, unsupported, f)
            if axis is None:
                continue
            ang = f.params.get("angle_deg", 360.0)
            profile = [{"kind": "region", "sketch": f"${sketch_op_index[src]}", "centroid": c,
                        "hint_index": 0} for c in _region_points(sketch)]
            ops.append({"op": "add_feature",
                        "feature": {"type": "revolve", "name": f.sw_name,
                                    "params": {"mode": f.params.get("mode", "boss"),
                                               "angle": {"value": ang, "expr": None}},
                                    "refs": {"profile": profile, "axis": axis}}})
            _record(f.sw_name)

        elif f.kind == "loft":
            sections = [s for s in _loft_sections(part, f) if s in sketch_op_index]
            if len(sections) < 2:
                unsupported.append(SWUnsupported(
                    f.sw_name, f.sw_type,
                    f"loft needs >=2 reconstructable section sketches (found {len(sections)})"))
                continue
            secrefs = [{"kind": "region", "sketch": f"${sketch_op_index[s]}",
                        "centroid": _region_centroid(part.by_name[s]), "hint_index": 0}
                       for s in sections]
            ops.append({"op": "add_feature",
                        "feature": {"type": "loft", "name": f.sw_name,
                                    "params": {"mode": "boss"}, "refs": {"sections": secrefs}}})
            _record(f.sw_name)

        elif f.kind == "fillet":
            edges = _near_edges(f.params.get("edge_points", []))
            if not edges:
                unsupported.append(SWUnsupported(f.sw_name, f.sw_type, "no fillet edges resolved"))
                continue
            ops.append({"op": "add_feature",
                        "feature": {"type": "fillet", "name": f.sw_name,
                                    "params": {"radius": {"value": f.params["radius"], "expr": None}},
                                    "refs": {"edges": edges}}})
            dressup_points[len(ops) - 1] = f.params.get("edge_points", [])
            _record(f.sw_name)

        elif f.kind == "chamfer":
            edges = _near_edges(f.params.get("edge_points", []))
            if not edges:
                unsupported.append(SWUnsupported(f.sw_name, f.sw_type, "no chamfer edges resolved"))
                continue
            feat = {"type": "chamfer", "name": f.sw_name,
                    "params": {"length": {"value": f.params["length"], "expr": None}},
                    "refs": {"edges": edges}}
            if "angle_deg" in f.params:     # unequal: distance on the reference face, angle
                feat["params"].update({"type": "distance_angle",
                                       "angle": {"value": f.params["angle_deg"], "expr": None}})
                feat["refs"]["reference_face"] = {"of": "face", "near": _T(f.params["reference_point"]),
                                                  "count": 1}
            ops.append({"op": "add_feature", "feature": feat})
            dressup_points[len(ops) - 1] = f.params.get("edge_points", [])
            _record(f.sw_name)

        elif f.kind == "shell":
            pts = f.params.get("face_points", [])
            # One face query per open face; a closed shell (no removed faces) omits `remove`.
            refs = {"remove": [{"of": "face", "near": _T(p), "count": 1} for p in pts]} \
                if pts else {}
            ops.append({"op": "add_feature",
                        "feature": {"type": "shell", "name": f.sw_name,
                                    "params": {"thickness": {"value": f.params["thickness"],
                                                             "expr": None}}, "refs": refs}})
            _record(f.sw_name)

        elif f.kind == "linear_pattern":
            seeds = _seed_refs(f.params.get("seed_names", []))
            if not seeds:
                unsupported.append(SWUnsupported(
                    f.sw_name, f.sw_type, "linear-pattern seed feature(s) not reconstructed"))
                continue
            dir1 = {"kind": "axis", "axis": _T(f.params["dir1_model"])}
            params = {"count1": f.params["count1"],
                      "spacing1": {"value": f.params["spacing1"], "expr": None}}
            refs = {"dir1": dir1}
            if f.params.get("count2"):
                params["count2"] = f.params["count2"]
                params["spacing2"] = {"value": f.params["spacing2"], "expr": None}
                refs["dir2"] = {"kind": "axis", "axis": _T(f.params["dir2_model"])}
            _per_seed("linear_pattern", f.sw_name, params, refs, seeds)

        elif f.kind == "circular_pattern":
            seeds = _seed_refs(f.params.get("seed_names", []))
            if not seeds:
                unsupported.append(SWUnsupported(
                    f.sw_name, f.sw_type, "circular-pattern seed feature(s) not reconstructed"))
                continue
            if "axis_model" not in f.params:
                continue  # already reported while reading it
            axis = {"kind": "axis", "axis": _T(f.params["axis_model"]),
                    "origin": _T(f.params["axis_origin_model"])}
            params = {"count": f.params["count"],
                      "angle": {"value": f.params.get("angle_deg", 360.0), "expr": None}}
            _per_seed("circular_pattern", f.sw_name, params, {"axis": axis}, seeds)

        elif f.kind == "mirror":
            seeds = _seed_refs(f.params.get("seed_names", []))
            plane = _PRINCIPAL_PLANE.get(f.params.get("plane_principal"))
            if not seeds or not plane:
                unsupported.append(SWUnsupported(
                    f.sw_name, f.sw_type,
                    "mirror seed feature(s) or mirror plane not reconstructed"))
                continue
            off = f.params.get("plane_offset_model") or 0.0
            dressups = [sd for sd in seeds if int(sd[1:]) in dressup_points]
            solids = [sd for sd in seeds if sd not in dressups]
            start = len(ops)
            if abs(off) > 1e-6:
                # The mirror plane sits off its principal plane: given by point and normal (the
                # model's +X/+Y/+Z are the engine right/top/front normals).
                n = list(_PLANE_BASIS[f.params["plane_principal"]][2])
                _per_seed("mirror", f.sw_name, {"plane_point": [off * c for c in n],
                                                "plane_normal": n}, {}, solids)
            else:
                _per_seed("mirror", f.sw_name, {}, {"plane": plane}, solids)
            # Mirrored fillets/chamfers, after the solids they round: the same dress-up at the
            # reflected edges (n . x = off in model axes).
            m = {"right": 0, "top": 1, "front": 2}[f.params["plane_principal"]]
            for sd in dressups:
                src = ops[int(sd[1:])]["feature"]
                pts = []
                for p in dressup_points[int(sd[1:])]:
                    q = list(p)
                    q[m] = 2 * off - q[m]
                    pts.append(q)
                ops.append({"op": "add_feature", "feature": {
                    **src, "name": f"{f.sw_name} ({src['name']})",
                    "refs": {"edges": _near_edges(pts)}}})
                dressup_points[len(ops) - 1] = pts
            _record(f.sw_name, len(ops) - start)

        elif f.kind == "hole":
            groups = _hole_groups(f.params.get("holes") or [])
            if not groups:
                unsupported.append(SWUnsupported(f.sw_name, f.sw_type, "no holes measured"))
                continue
            for k, (spec, entries) in enumerate(groups):
                params = {key: ({"value": v, "expr": None} if isinstance(v, float) else v)
                          for key, v in spec.items() if key != "direction"}
                params["world_points"] = [_T(p) for p in entries]
                ops.append({"op": "add_feature", "feature": {
                    "type": "hole", "name": f.sw_name if k == 0 else f"{f.sw_name} ({k + 1})",
                    "params": params,
                    "refs": {"face": {"of": "face", "near": _T(entries[0]), "count": 1}}}})
            _record(f.sw_name, len(groups))

        elif f.kind == "helix":
            if "ccw" not in f.params:
                continue    # reported by the reader
            # The engine's helix climbs its base plane's normal from the plane origin, its start
            # angle measured from that plane's u axis (world +X in the plane, else +Y).
            c, n = _T(f.params["center_model"]), _dir_T(f.params["axis_model"])
            r0 = [a - b for a, b in zip(_T(f.params["start_model"]), c)]
            u = [1.0, 0.0, 0.0] if abs(n[0]) < 1 - 1e-9 else [0.0, 1.0, 0.0]
            k = sum(a * b for a, b in zip(u, n))
            u = [a - k * b for a, b in zip(u, n)]
            u = [a / math.sqrt(sum(x * x for x in u)) for a in u]
            v = [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]]
            angle = math.degrees(math.atan2(sum(a * b for a, b in zip(r0, v)),
                                            sum(a * b for a, b in zip(r0, u))))
            ops.append({"op": "add_feature", "feature": {
                "type": "plane", "name": f"{f.sw_name}_Plane",
                "params": {"method": "point_normal", "origin": c, "normal": n}}})
            ops.append({"op": "add_feature", "feature": {
                "type": "helix", "name": f.sw_name,
                "params": {"radius": f.params["radius"], "pitch": f.params["pitch"],
                           "turns": f.params["turns"],
                           "height": round(f.params["pitch"] * f.params["turns"], 6),
                           "start_angle": round(angle, 6),
                           "ccw": f.params["ccw"]},
                "refs": {"base": {"kind": "datum", "feature": f"${len(ops) - 1}"}}}})
            sketch_op_index[f.sw_name] = len(ops) - 1   # a sweep path
            _record(f.sw_name)

        elif f.kind == "sweep":
            prof, path = f.params.get("profile"), f.params.get("path")
            if prof not in sketch_op_index or path not in sketch_op_index:
                if prof and path:
                    unsupported.append(SWUnsupported(
                        f.sw_name, f.sw_type, "the sweep's profile or path was not rebuilt"))
                continue
            profile = [{"kind": "region", "sketch": f"${sketch_op_index[prof]}", "centroid": c,
                        "hint_index": 0} for c in _region_points(part.by_name[prof])]
            ops.append({"op": "add_feature", "feature": {
                "type": "sweep", "name": f.sw_name,
                "params": {"mode": f.params["mode"], "orientation": "follow_path"},
                "refs": {"profile": profile, "path": f"${sketch_op_index[path]}"}}})
            if f.params.get("no_faces"):
                ops[-1]["sw_optional"] = f.sw_type  # suppressed unless the part needs it
            _record(f.sw_name)

        elif f.kind == "draft" and "walls" in f.params:
            # A positive angle turns a wall's outward normal toward the pull direction, so the
            # walls go in one engine draft per sense.
            groups = [[w for w in f.params["walls"] if w["toward_pull"] == up]
                      for up in (True, False)]
            groups = [(g, 1.0 if g[0]["toward_pull"] else -1.0) for g in groups if g]
            for k, (walls, sign) in enumerate(groups):
                ops.append({"op": "add_feature", "feature": {
                    "type": "draft", "name": f.sw_name if k == 0 else f"{f.sw_name} ({k + 1})",
                    "params": {"angle": {"value": sign * f.params["angle_deg"], "expr": None},
                               "pull_dir": _dir_T(f.params["pull"])},
                    "refs": {"neutral": {"of": "face", "near": _T(f.params["neutral_point"]),
                                         "count": 1},
                             "faces": [{"of": "face", "near": _T(w["point"]), "count": 1}
                                       for w in walls]}}})
            _record(f.sw_name, len(groups))

        elif f.kind == "imported":
            # The body itself is filled in by the caller from the import it checks against
            # (``sw_local_body`` names it); it is in SolidWorks' Y-up frame, so it is turned
            # Z-up like everything else the tree builds.
            ops.append({"op": "add_feature", "sw_local_body": f.params["local_body"],
                        "sw_in_part": f.params["in_part"],
                        "feature": {"type": "import", "name": f.sw_name, "params": {}}})
            ops.append({"op": "add_feature", "feature": {
                "type": "transform", "name": f"{f.sw_name} (Y-up to Z-up)",
                "params": {"body": f"${len(ops) - 1}", "angle": 90.0, "axis": [1.0, 0.0, 0.0]}}})
            _record(f.sw_name, 2)

        elif f.kind in ("plane", "axis"):
            # Datum planes used only as sketch supports are folded into sketch offsets; emit nothing.
            # (A standalone/visible datum could be added later; not needed for reconstruction.)
            continue
        # Any other kind already produced an SWUnsupported during extraction.

    return ops, unsupported


# --------------------------------------------------------------------------- assembly
# SW Y-up -> engine Z-up rotation matrix and its inverse (point map T(x,y,z)=(x,-z,y)).
_TR = [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]]
_TR_INV = [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]]


def _matmul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]



def _component_xform16(comp: "SWComponent") -> list[float]:
    """A row-major 4x4 placement matrix (engine coords) for an assembly component.

    The SW component-local→assembly transform M_sw=(R_sw,t_sw) maps to engine space as
    M_eng = T · M_sw · T⁻¹ : R_eng = T_R·R_sw·T_R⁻¹, t_eng = T(t_sw). Laid out as
    [r00,r01,r02,tx, r10,r11,r12,ty, r20,r21,r22,tz, 0,0,0,1] (matches the engine's xform16)."""
    R_sw = [comp.rot[0:3], comp.rot[3:6], comp.rot[6:9]]
    R = _matmul(_matmul(_TR, R_sw), _TR_INV)
    t = _T(comp.trans_mm)
    return [R[0][0], R[0][1], R[0][2], t[0],
            R[1][0], R[1][1], R[1][2], t[1],
            R[2][0], R[2][1], R[2][2], t[2],
            0.0, 0.0, 0.0, 1.0]


def _split(unsupported: list[SWUnsupported]) -> tuple[list[dict], list[dict]]:
    blocking, degraded = [], []
    for u in unsupported:
        rec = {"sw_name": u.sw_name, "sw_type": u.sw_type, "reason": u.reason}
        (degraded if u.severity == "degraded" else blocking).append(rec)
    return blocking, degraded


def _translate_assembly(part: SWPart) -> dict:
    """Rebuild an assembly the way the engine models them: each distinct component file is its
    OWN document (a part rebuilt from its feature tree, or a sub-assembly, recursively), saved
    to a .step+ and placed in an ASSEMBLY document via asm_insert_component with a 4x4
    transform. A part whose features cannot all be rebuilt carries its own ``blocking`` list;
    the importer brings that part in as its exact solid instead of refusing the assembly.

    Returns {"is_assembly", "components": [{name, part_key, kind, xform16, ...}],
    "unsupported"} where a part row has ``ops``/``blocking``/``degraded``/``feature_count`` and
    an assembly row has ``sub`` (this structure again)."""
    rows: dict[str, dict] = {}
    components: list[dict] = []
    for comp in part.components:
        key = comp.part.path
        if key not in rows:
            if comp.part.is_assembly:
                rows[key] = {"kind": "assembly", "sub": _translate_assembly(comp.part)}
            else:
                ops, unsup = _translate_part_features(comp.part)
                blocking, degraded = _split(list(comp.part.unsupported) + unsup)
                if not ops and not blocking:
                    blocking.append({"sw_name": comp.part.name, "sw_type": "Part",
                                     "reason": "no feature built a solid"})
                rows[key] = {"kind": "part", "ops": ops, "blocking": blocking,
                             "degraded": degraded, "feature_count": len(comp.part.features),
                             "sw_volume_mm3": comp.part.volume_mm3}
        components.append({"name": comp.name, "part_key": key,
                           "xform16": _component_xform16(comp), **rows[key]})
    return {"is_assembly": True, "name": part.name, "components": components,
            "unsupported": list(part.unsupported)}


def resolve(path: str) -> dict:
    """Open a SolidWorks part via COM, reconstruct its feature tree, and return a build plan.

    Returns ``{"name", "ops", "blocking", "degraded", "feature_count"}`` where:
      * ``ops``       — the ``doc_apply_ops`` op list that rebuilds the part as an editable tree;
      * ``blocking``  — features that could NOT be faithfully rebuilt (each {sw_name, sw_type,
                        reason}); a non-empty list means the import must be refused;
      * ``degraded``  — features rebuilt exactly but with some parametric intent lost (e.g. an
                        unlinked driving dimension); reportable, not fatal.
    Raises :class:`SolidWorksUnavailable` if SolidWorks/pywin32 can't be used here."""
    part = extract_part(path)
    t = translate(part)
    blocking, degraded = _split(t["unsupported"])
    out = {"name": part.name, "blocking": blocking, "degraded": degraded}
    if t.get("is_assembly"):
        out["is_assembly"] = True
        out["components"] = t["components"]
    else:
        out["ops"] = t["ops"]
        out["feature_count"] = len(part.features)
        out["sw_volume_mm3"] = part.volume_mm3
    return out


def resolve_native(path: str, provenance=None) -> dict:
    """:func:`resolve` for a part, read from the file itself (``sw_native``), no SolidWorks.

    ``provenance`` is the part body's feature provenance (the native import's
    ``solidworks_source.feature_provenance`` sidecar); without it, features whose parameters
    come from the body (patterns, fillet edges, ...) are reported blocking. There is no
    ``sw_volume_mm3``: the caller checks the rebuild against the exact body it imported."""
    from services.sw_import.sw_native import extract_part_native  # noqa: PLC0415
    part = extract_part_native(path, provenance)
    t = translate(part)
    blocking, degraded = _split(t["unsupported"])
    return {"name": part.name, "blocking": blocking, "degraded": degraded, "ops": t["ops"],
            "feature_count": len(part.features)}


def _hole_groups(holes: list[dict]) -> list[tuple[dict, list]]:
    """Holes of one Hole Wizard feature grouped into engine hole features: the same hole
    (style, sizes, end, direction) entered on the same plane, in the order SolidWorks lists them."""
    out: list[tuple[dict, list]] = []
    for h in holes:
        spec = {k: v for k, v in h.items() if k != "entry"}
        d = h["direction"]
        level = round(sum(x * y for x, y in zip(h["entry"], d)), 4)
        for s, entries in out:
            if s == spec and round(sum(x * y for x, y in zip(entries[0], d)), 4) == level:
                entries.append(h["entry"])
                break
        else:
            out.append((spec, [h["entry"]]))
    return out


def _revolve_axis(sketch: SWFeature, unsupported: list[SWUnsupported],
                  feat: SWFeature) -> dict | None:
    """The revolve axis = the single construction centerline in the profile sketch, expressed as an
    explicit engine axis {axis:[dir], origin:[pt]}. Refuses if there isn't exactly one."""
    if _frame(sketch) is None:
        unsupported.append(SWUnsupported(feat.sw_name, feat.sw_type,
                                         "revolve profile's sketch plane could not be read"))
        return None
    centerlines = [e for e in sketch.entities if e.construction and e.type == "line"]
    if feat.params.get("axis_entity"):     # read from the body when there are several
        centerlines = [e for e in centerlines if e.id == feat.params["axis_entity"]]
    if len(centerlines) != 1:
        unsupported.append(SWUnsupported(
            feat.sw_name, feat.sw_type,
            f"revolve axis ambiguous: expected one construction centerline, found "
            f"{len(centerlines)} (axis from a model edge / reference axis not supported yet)"))
        return None
    cl = centerlines[0]
    p1, p2 = cl.data["p1"], cl.data["p2"]
    origin = _sketch_point_engine(sketch, p1)
    direction = [b - a for a, b in zip(origin, _sketch_point_engine(sketch, p2))]
    return {"kind": "axis", "axis": [round(x, 6) for x in direction],
            "origin": [round(x, 6) for x in origin]}


def _last_sketch_before(part: SWPart, target: SWFeature) -> str | None:
    """Name of the nearest preceding sketch feature (the profile an extrude/cut consumes)."""
    last = None
    for f in part.features:
        if f is target:
            break
        if f.kind == "sketch":
            last = f.sw_name
    return last


def _loft_sections(part: SWFeature, target: SWFeature) -> list[str]:
    """Best-effort: all sketches before the loft, in order (refined once loft wiring is read from
    the loft feature definition)."""
    out: list[str] = []
    for f in part.features:
        if f is target:
            break
        if f.kind == "sketch":
            out.append(f.sw_name)
    return out
