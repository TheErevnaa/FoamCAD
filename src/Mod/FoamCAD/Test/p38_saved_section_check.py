# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamMesh section that a save writes is the one of today's model, not of the save before (F-11-1, F-11-2).

After each change the section in the saved file is compared with one built afresh. A named surface that was deleted and
made again has its geometry files. The CFD Data panel's operation (PUB.FOAMMESH_MEASURE) reads the same cache.
F-25-6: a refinement box that touches the body does not put the names on the body into review.
F-11-7: faces named on a moved link are handed over, or refused with a text that speaks of the link.
Run: Distribution/run_checks.py --filter p38_saved_section_check
"""
import dataclasses
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, mm, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.publish import foammesh_container, foammesh_handoff  # noqa: E402

OTHER_EACH_TIME = ("producer", "sha256", "sha256ByFile", "bytes", "source")


def differ(a, b, at=""):
    if isinstance(a, dict) and isinstance(b, dict):
        return [x for k in sorted(set(a) | set(b)) if k not in OTHER_EACH_TIME
                for x in differ(a.get(k, "<absent>"), b.get(k, "<absent>"), "%s/%s" % (at, k))]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [x for i, (p, q) in enumerate(zip(a, b)) for x in differ(p, q, "%s[%d]" % (at, i))]
    if a == b or isinstance(a, float) and isinstance(b, float) and abs(a - b) <= 1e-9 * max(abs(a), abs(b), 1e-9):
        return []
    return ["%s: saved %s, now %s" % (at, str(a)[:60], str(b)[:60])]


class Case(Model):
    """A duct with fluid on a solid plate, saved once."""

    def __init__(self):
        super().__init__("Case")
        for name, height, z in (("Duct", 40, 0), ("Plate", 5, -5)):
            box = self.doc.addObject("Part::Box", name)
            box.Length, box.Width, box.Height = 100, 50, height
            box.Placement.Base = V(0, 0, z)
        self.doc.recompute()
        foammesh_handoff.remember_session(self.facade)
        self.inlet = self.faces("Duct", lambda c, f: abs(c.x) < 1e-6)
        self.must("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=self.inlet)
        self.must("SEM.SURFACE.CREATE", name="wall", role="wall", members=self.faces("Duct", lambda c, f: abs(c.x) > 1e-6))
        self.must("SEM.SURFACE.CREATE", name="skin", role="wall", members=self.faces("Plate"))
        self.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Duct"])
        self.must("SEM.VOLUME.CREATE", name="metal", role="solid_volume", members=["Plate"])
        self.path = os.path.join(tempfile.mkdtemp(), "case.foamcad")
        self.doc.saveAs(self.path)

    def saved(self):
        with foammesh_container.open_document_zip(self.path) as z:
            return json.loads(z.read("FoamMesh/handoff.json").decode("utf-8"))

    def same(self, label):
        self.doc.recompute()
        self.doc.save()
        now, _files = foammesh_handoff.build_section(self.doc, self.table, self.graph.head, tempfile.mkdtemp())
        found = differ(self.saved(), json.loads(json.dumps(now)))
        check(label, not found, "%d differences, %s" % (len(found), found[:2]))


def region_type(case):
    row = case.table.find_by_export_name("metal")
    case.table.regions[row.sem_id] = dataclasses.replace(row, region_type="fluid")


def inside_point(case):
    row = case.table.find_by_export_name("metal")
    case.table.regions[row.sem_id] = dataclasses.replace(row, inside_point=(10.0, 10.0, -2.0))


def plane(case, x=50):
    case.doc.addObject("Part::DatumPlane", "Mid").Placement.Base = V(x, 0, 0)


def move_plane(case):
    case.doc.Mid.Placement = FoamApp.Placement(V(70, 0, 0), FoamApp.Rotation())


def refinement(case):
    case.must("CFD.REFINEMENT_VOLUME", around=["Duct"], level=3, name="Wake", margin=mm(10))


def level(case):
    next(o for o in case.doc.Objects if hasattr(o, "RefinementLevel")).RefinementLevel = 5


def again(case):
    case.must("SEM.REGION.DELETE", regions=[case.region("inlet")])
    case.must("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=case.inlet)


STEPS = (  # one after the other on the same model, as a user works
    ("control: nothing changed", lambda c: None),
    ("F-11-1 datum plane added", plane),
    ("F-11-1 datum plane moved", move_plane),
    ("F-11-1 datum plane renamed", lambda c: setattr(c.doc.Mid, "Label", "Station 70")),
    ("F-11-1 refinement volume added", refinement),
    ("F-11-1 refinement level changed", level),
    ("F-11-1 domain fluid set to water", lambda c: c.must("CAD.MATERIAL.FLUID.SET", fluid="water")),
    ("F-11-1 material of the solid", lambda c: c.must("CAD.MATERIAL.SET", objects=["Plate"], material="Steel")),
    ("F-11-1 region type changed", region_type),
    ("F-11-1 inside point stored", inside_point),
    ("F-11-1 datum plane deleted", lambda c: c.doc.removeObject("Mid")),
    ("F-11-2 inlet deleted and made again", again),
    ("control: a surface renamed", lambda c: c.must("SEM.RENAME.EXPORT", region=c.region("wall"), name="casing")),
    ("control: a body resized", lambda c: setattr(c.doc.Duct, "Width", 60)),
)


def second_save():
    """F-11-1, F-11-2 the section of the next save"""
    case = Case()
    for label, change in STEPS:
        try:
            change(case)
        except RuntimeError as exc:
            check(label + ": the change is made", False, exc)
            continue
        case.same(label)
    inlet = next(s for s in case.saved()["surfaces"] if s["name"] == "inlet")
    files = [key for key in ("brep", "step", "stl") if (inlet.get("in") or {}).get(key)]
    check("F-11-2 the new inlet has its geometry files", len(files) == 3, files)


def panel():
    """F-11-1 the CFD Data panel"""
    case = Case()
    case.must("PUB.FOAMMESH_MEASURE")
    plane(case)
    case.doc.recompute()
    for label, more in (("F-11-1 measured again without being told to", {}), ("control: remeasure", {"remeasure": True})):
        setup = case.must("PUB.FOAMMESH_MEASURE", **more).artifacts[-1].payload["setup_mm"]
        check(label + ": the new datum plane is there", len(setup.get("datums") or ()) == 1, setup.get("datums"))


def touching_box():
    """F-25-6 names on a body inside a refinement box"""
    for label, margin in (("control: box 10 mm larger", 10), ("F-25-6 box as large as the body", 0)):
        case = Case()
        result = case.run("CFD.REFINEMENT_VOLUME", around=["Duct"], level=3, name="Wake", margin=mm(margin))
        check(label + ": no region needs review", result.status.value == "COMMITTED", str(result.message)[:160])


def linked():
    """F-11-7 names on a link"""
    for label, shift in (("control: link at the origin", 0), ("F-11-7 link moved by 300 mm", 300)):
        model = Model("Linked")
        box = model.feature("Box", Part.makeBox(100, 50, 40))
        link = model.doc.addObject("App::Link", "Copy")
        link.LinkedObject = box
        link.Placement.Base = V(0, shift, 0)
        box.Visibility = False
        model.doc.recompute()
        model.must("SEM.SURFACE.CREATE", name="wall", role="wall", members=["Copy.Face%d" % i for i in range(1, 7)])
        result, data = handoff(model)
        centre = data["surfaces"][0]["centroid"] if result.succeeded and data.get("surfaces") else None
        check(label, centre is not None and abs(centre[1] - (shift + 25) / 1000) < 1e-6 or "link" in str(result.message).lower()
              and "tree" not in str(result.message).lower(), "%s; centre %s" % (str(result.message)[:160], centre))
        model.close()


if is_main(__name__):
    watchdog(170)
    foammesh_handoff.install_observer()
    raise SystemExit(finish(second_save, panel, touching_box, linked))
