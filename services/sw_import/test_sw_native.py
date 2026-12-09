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
