"""The native SolidWorks feature-tree reader against what SolidWorks itself reports.

``corpora/sw_fixtures/com_oracle.json`` is SolidWorks 2026's own COM reading of the fixture
parts (``tools/sw_oracle/com_dump.py``); ``provenance/`` holds each part's body provenance as
the native import writes it. No SolidWorks is needed to run these.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from services.sw_import import sw_native
from services.sw_import.sw_translate import translate
from tools.sw_oracle.compare import compare_part

FIXTURES = Path(os.environ.get("CHUDWARE_SW_FIXTURES")
                or Path(__file__).resolve().parents[2] / "corpora" / "sw_fixtures")
ORACLE = json.loads((FIXTURES / "com_oracle.json").read_text(encoding="utf-8"))["parts"]


def _read(name: str):
    return sw_native.extract_part_native(str(FIXTURES / name),
                                         FIXTURES / "provenance" / f"{Path(name).stem}.json")


@pytest.mark.parametrize("name", sorted(ORACLE))
def test_native_tree_matches_solidworks(name):
    part = _read(name)
    misses = {field: [d for ok, d in rows if not ok]
              for field, rows in compare_part(ORACLE[name], part).items()}
    assert not {k: v for k, v in misses.items() if v}, misses
    assert not part.unsupported, part.unsupported


@pytest.mark.parametrize("name", sorted(ORACLE))
def test_native_tree_translates_without_gaps(name):
    t = translate(_read(name))
    assert t["ops"] and not t["unsupported"], t["unsupported"]


def test_without_provenance_body_derived_features_are_reported():
    part = sw_native.extract_part_native(str(FIXTURES / "fillet_box.SLDPRT"))
    fillet = part.by_name["Fillet1"]
    assert fillet.params["radius"] == 3.0
    assert [u.sw_name for u in part.unsupported] == ["Fillet1"]


def test_sketch_relations_reference_sketch_entities():
    sk = _read("asym_front.SLDPRT").by_name["Sketch1"]
    ids = {e.id for e in sk.entities}
    assert sk.constraints
    for c in sk.constraints:
        assert {r.split(".")[0] for r in c.refs} <= ids, c


def test_parameters_read_counts_and_lengths():
    part = _read("linpat_holes.SLDPRT")
    lp = part.by_name["LPattern1"].params
    assert (lp["count1"], lp["spacing1"], lp["dir1_model"]) == (4, 20.0, [1.0, 0.0, 0.0])
    assert part.by_name["LPattern1"].params["seed_names"] == ["Cut-Extrude1"]


def test_hole_groups_split_by_spec_and_entry_plane():
    from services.sw_import.sw_translate import _hole_groups
    h = {"direction": [0.0, 0.0, 1.0], "style": "simple", "diameter": 3.0, "end": "through_all"}
    holes = [{**h, "entry": [0, 0, -8]}, {**h, "entry": [10, 0, -8]},
             {**h, "entry": [0, 10, -2]}, {**h, "diameter": 4.0, "entry": [5, 5, -8]}]
    groups = _hole_groups(holes)
    assert [len(e) for _, e in groups] == [2, 1, 1]
    assert groups[0][1] == [[0, 0, -8], [10, 0, -8]]


def test_tilted_sketch_turns_into_the_engine_plane_axes():
    import math
    from services.sw_import.sw_feature_import import SWFeature
    from services.sw_import.sw_translate import _tilted_plane, _turn_entity
    # A sketch plane tilted 30 deg about model X, through model (0, 5, 0): its x axis is model X.
    c, s = math.cos(math.radians(30)), math.sin(math.radians(30))
    sx, sy, n = [1, 0, 0], [0, c, s], [0, -s, c]
    rot = [sx[0], sy[0], n[0], sx[1], sy[1], n[1], sx[2], sy[2], n[2]]
    o = [0, 5, 0]
    trans = [-sum(o[i] * rot[3 * i + j] for i in range(3)) for j in range(3)]
    f = SWFeature("Sketch9", "ProfileFeature", "sketch")
    f.plane = {"principal": None, "rot": rot, "trans_mm": trans}
    origin, normal, turn = _tilted_plane(f)
    assert origin == [0.0, 0.0, 5.0]
    assert normal == pytest.approx([0.0, -c, -s])
    assert turn == pytest.approx(0.0, abs=1e-9)
    # A sketch whose x axis is model Y-ish is turned by 90 deg: (1, 0) lands on (0, 1).
    rot2 = [sy[0], -sx[0], n[0], sy[1], -sx[1], n[1], sy[2], -sx[2], n[2]]
    f.plane = {"principal": None, "rot": rot2, "trans_mm": trans}
    _, _, turn2 = _tilted_plane(f)
    assert turn2 == pytest.approx(90.0)
    assert _turn_entity({"type": "line", "p1": [1, 0], "p2": [0, 0]}, turn2)["p1"] == \
        pytest.approx([0.0, 1.0])


def test_relations_the_coordinates_violate_are_dropped_and_point_on_curve_is_point_on():
    from services.sw_import.sw_feature_import import SWConstraint, SWEntity, SWFeature
    from services.sw_import.sw_translate import _sketch_ops
    f = SWFeature("Sketch1", "ProfileFeature", "sketch")
    # The top plane, its sketch axes as SolidWorks stores them (model axes).
    f.plane = {"principal": "top", "rot": [1, 0, 0, 0, 0, 1, 0, -1, 0], "trans_mm": [0, 0, 0]}
    f.entities = [SWEntity("e0", "line", False, {"p1": [0.0, 0.0], "p2": [10.0, 0.0]}),
                  SWEntity("e1", "line", False, {"p1": [20.0, 0.0], "p2": [20.0, 5.0]})]
    f.constraints = [SWConstraint("horizontal", ["e0"]),
                     SWConstraint("horizontal", ["e1"]),        # e1 is vertical: misread
                     SWConstraint("coincident", ["e0", "e1.p1"]),
                     SWConstraint("midpoint", ["e0", "e1.p2"])]  # not e0's midpoint: misread
    unsupported: list = []
    ops, k = _sketch_ops(f, 0, unsupported)
    cons = ops[k]["feature"]["params"]["constraints"]
    assert [(c["type"], c["refs"]) for c in cons] == [
        ("horizontal", ["e0"]), ("point_on", ["e1.p1", "e0"])]
    assert any("2 relation(s) dropped" in u.reason and u.severity == "degraded"
               for u in unsupported)
