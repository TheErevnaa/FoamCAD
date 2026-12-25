# SPDX-License-Identifier: LGPL-2.1-or-later
"""One solid is one body for FoamMesh, whatever is named on it (F-11-21).

A cell-zone intent on a body that is a named volume already belongs to that volume: one body, its name and surfaces, the role
of the intent. Two roles that contradict each other are a blocking finding with both names.
Run: Distribution/run_checks.py --filter p38_one_body_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, name_rest, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.publish import foammesh_handoff  # noqa: E402
from foamcad.revision.persistence import load_from_document, save_to_document  # noqa: E402

INTENT, VOLUME = "SEM.CELL_ZONE_INTENT.CREATE", "SEM.VOLUME.CREATE"
# label, the role of the volume "air" (None: no volume), what is named on the same solid after it, the role wanted, the names in the finding
CASES = (
    ("control: the volume alone", "fluid_volume", (), "stationary", ()),
    ("control: an intent alone", None, ((INTENT, "zone_a", {"role": "porous_volume"}),), "porous", ()),
    ("F-11-21 intent", "fluid_volume", ((INTENT, "zone_a", {}),), "stationary", ()),
    ("F-11-21 porous intent", "fluid_volume", ((INTENT, "zone_a", {"role": "porous_volume"}),), "porous", ()),
    ("F-11-21 porous intent, first in the alphabet", "fluid_volume", ((INTENT, "a_zone", {"role": "porous_volume"}),), "porous", ()),
    ("F-11-21 porous and rotating intent", "fluid_volume",
     ((INTENT, "zone_a", {"role": "porous_volume"}), (INTENT, "zone_b", {"role": "rotating_volume"})), None, ("zone_a", "zone_b")),
    ("F-11-21 porous intent on a solid", "solid_volume", ((INTENT, "zone_a", {"role": "porous_volume"}),), None, ("air", "zone_a")),
    ("F-11-21 a second volume of another role", "fluid_volume", ((VOLUME, "zone_a", {"role": "solid_volume"}),), None, ("air", "zone_a")),
)


def build(role, more):
    model = Model("One")
    model.feature("Air", Part.makeBox(200, 100, 100))
    if role:
        model.must(VOLUME, name="air", role=role, members=["Air"])
    model.must("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["Air.Face1"])
    name_rest(model, "Air", "wall")
    for command, name, params in more:
        model.must(command, name=name, members=["Air"], **params)
    return model


def judge(label, model, wanted, names, volume="air"):
    result, data = handoff(model)
    bodies = data.get("bodies", [])
    blocking = [f["message"] for f in data.get("validation", {}).get("findings", ()) if f["severity"] == "blocking"]
    check(label + ": one body for the one solid", len(bodies) == 1, [(b["name"], b["role"]) for b in bodies] or str(result.message)[:200])
    if wanted:
        got = [(b["name"], b["role"], len(b["boundarySurfaces"])) for b in bodies]
        check(label + ": name, role and surfaces", got == [(volume, wanted, 2)] and not blocking, (got, blocking[:1]))
    else:
        check(label + ": a blocking finding with both names", any(all(n in text for n in names) for text in blocking), blocking[:2])
    known = {b["id"] for b in bodies[:1]}
    rows = [row["region"] for row in data.get("setup", {}).get("regions", ())]
    check(label + ": the measured data has the same one body", len(rows) == 1 and set(rows) == known, rows)


def named_twice():
    """F-11-21 one solid named more than once"""
    for label, role, more, wanted, names in CASES:
        model = build(role, more)
        judge(label, model, wanted, names, "air" if role else "zone_a")
        model.close()


def saved_before():
    """F-11-21 a file that holds the volume and the intent as two regions"""
    model = build("fluid_volume", CASES[3][2])
    save_to_document(model.doc, model.table)
    path = os.path.join(tempfile.mkdtemp(), "before.foamcad")
    model.doc.saveAs(path)
    model.close()
    doc = FoamApp.openDocument(path)
    table = load_from_document(doc)
    data, _cache = foammesh_handoff.build_section(doc, table, foammesh_handoff.latest_revision(table), tempfile.mkdtemp())
    got = [(b["name"], b["role"], len(b["boundarySurfaces"])) for b in data["bodies"]]
    check("F-11-21 saved, opened: one porous body", got == [("air", "porous", 2)], got)
    check("control: both regions are still in the opened file", {"air", "zone_a"} <= {r.export_name for r in table.regions.values()})


def two_solids():
    """control: an intent on a solid of its own stays a body"""
    model = build("fluid_volume", ())
    model.feature("Core", Part.makeBox(20, 20, 20, V(300, 0, 0)))
    model.must(INTENT, name="core", role="porous_volume", members=["Core"])
    name_rest(model, "Core", "core_wall")
    _result, data = handoff(model)
    got = sorted((b["name"], b["role"]) for b in data.get("bodies", ()))
    check("control: two solids, two bodies", got == [("air", "stationary"), ("core", "porous")], got)
    model.close()
    model = build("fluid_volume", ())
    model.feature("Core", Part.makeBox(20, 20, 20, V(300, 0, 0)))
    model.must(VOLUME, name="core", role="fluid_volume", members=["Core"])
    name_rest(model, "Core", "core_wall")
    model.must(INTENT, name="zone_a", role="porous_volume", members=["Air", "Core"])
    _result, data = handoff(model)
    got = sorted((b["name"], b["role"]) for b in data.get("bodies", ()))
    check("F-11-21 one intent on two named bodies: both are porous", got == [("air", "porous"), ("core", "porous")], got)


if is_main(__name__):
    watchdog(170)
    raise SystemExit(finish(named_twice, saved_before, two_solids))
