# SPDX-License-Identifier: LGPL-2.1-or-later
"""A deleted region takes what refers to it along, and one bad entry in a file never costs the other names (F-11-22).

A table is given the names of a routed command, an Undo or a Redo by `restore_head_state`; rows of earlier revisions
that belong to a region no longer there made the saved file unreadable, and all names were gone at the next opening.
Run: Distribution/run_checks.py --filter p38_region_delete_check
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, is_main, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.revision import persistence  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import new_surface_region_id  # noqa: E402
from foamcad.semantic.region import RevisionMembership  # noqa: E402

ALL = ["air", "inlet", "outlet", "skin", "wall", "zone_a"]


class Case(Model):
    def __init__(self):
        super().__init__("Names")
        self.feature("Duct", Part.makeBox(100, 50, 40))
        self.feature("Plate", Part.makeBox(100, 50, 5, V(0, 0, -5)))
        for name, x in (("inlet", 0), ("outlet", 100)):
            self.must("SEM.SURFACE.CREATE", name=name, role=name, members=self.faces("Duct", lambda c, f: abs(c.x - x) < 1e-6))
        self.must("SEM.SURFACE.CREATE", name="wall", role="wall", members=self.faces("Duct", lambda c, f: 1 < c.x < 99))
        self.must("SEM.SURFACE.CREATE", name="skin", role="wall", members=self.faces("Plate"))
        self.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Duct"])
        self.must("SEM.CELL_ZONE_INTENT.CREATE", name="zone_a", members=["Plate"])

    def names(self):
        return names(self.table, self.graph.head)

    def undo(self):
        self.must("DOC.HISTORY.UNDO")

    def redo(self):
        self.must("DOC.HISTORY.REDO")

    def reopened(self):
        """The names, each with its number of members, in the file saved now."""
        path = os.path.join(tempfile.mkdtemp(), "names.foamcad")
        history.save_to_document(self.facade)
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        return read(path)


def names(table, head):
    return {r.export_name: len(table.memberships[(r.sem_id, head)].members) if (r.sem_id, head) in table.memberships else 0
            for r in table.regions.values()}


def read(path):
    doc = FoamApp.openDocument(path)
    try:
        graph, _journal = history.load_from_document(doc)
        return names(persistence.load_from_document(doc), graph.head)
    except Exception as exc:  # noqa: BLE001 - what the user meets
        return "%s: %s" % (type(exc).__name__, str(exc)[:160])
    finally:
        FoamApp.closeDocument(doc.Name)


def orphans(table):
    return sum(sem_id not in table.regions for sem_id, _rev in table.memberships)


def deleted():
    """delete, undo, redo, then save and reopen"""
    for gone in (["wall"], ["air"], ["zone_a"], ["inlet", "outlet", "zone_a"], ALL):
        for steps in ("delete", "delete, undo", "delete, undo, redo"):
            case = Case()
            before = case.names()
            case.must("SEM.REGION.DELETE", regions=[case.region(n) for n in gone])
            wanted = {k: v for k, v in before.items() if k not in gone}
            if "undo" in steps:
                case.undo()
                check("control: %s, %s: the names are back" % (gone, steps[:12]), case.names() == before, case.names())
            if "redo" in steps:
                case.redo()
            elif "undo" in steps:
                wanted = before
            label = "F-11-22 %s: %s" % (", ".join(gone), steps)
            check(label + ": no row without its region", orphans(case.table) == 0, orphans(case.table))
            found = case.reopened()
            check(label + ": the file gives the names", found == wanted, "%s, not %s" % (found, wanted))


def named_and_undone():
    """a region that was made and undone"""
    case = Case()
    before = case.names()
    case.must("SEM.SURFACE.CREATE", name="lid", role="wall", intent="authoring_geometry", members=["Duct.Face6"])
    case.undo()
    check("F-11-22 made and undone: no row without its region", orphans(case.table) == 0, orphans(case.table))
    found = case.reopened()
    check("F-11-22 made and undone: the file gives the names", found == before, found)


def references():
    """what refers to a region goes along"""
    case = Case()
    for name, face in (("top", "Plate.Face6"), ("bottom", "Duct.Face5")):
        case.must("SEM.SURFACE.CREATE", name=name, role="interface_side", intent="authoring_geometry", members=[face])
    case.run("SEM.INTERFACE.CREATE", name="contact", side_a=case.region("bottom"), side_b=case.region("top"))
    check("control: the pair is there", "contact" in case.names(), case.names())
    before = persistence.head_state(case.table, case.graph.head)
    refused = case.run("SEM.REGION.DELETE", regions=[case.region("top")])
    check("control: a side of a pair is refused without force", not refused.succeeded and "contact" in refused.message,
          refused.message)
    top = case.region("top")
    result = case.must("SEM.REGION.DELETE", regions=[top], force=True)
    check("F-11-22 with force the pair goes along", "contact" not in case.names() and "top" not in case.names(), case.names())
    check("F-11-22 and the answer says so", any("contact" in w for w in result.warnings), result.warnings)
    state = persistence.head_state(case.table, case.graph.head)
    check("F-11-22 nothing names the deleted region", top not in state)
    case.undo()
    check("F-11-22 one undo brings both back", persistence.head_state(case.table, case.graph.head) == before)
    air = case.region("air")
    check("control: the pair or a face names the volume", air in before.split('"regions"')[0] + json.dumps(
        [r.pair.to_dict() for r in case.table.regions.values() if r.pair]))
    case.must("SEM.REGION.DELETE", regions=[air], force=True)
    state = persistence.head_state(case.table, case.graph.head)
    check("F-11-22 a deleted volume is no longer a parent", air not in state, state.count(air))
    check("F-11-22 and the pair stays", "contact" in case.names(), case.names())
    case.undo()
    check("F-11-22 its undo brings the parents back", persistence.head_state(case.table, case.graph.head) == before)


def damaged_file():
    """a file saved with such a row gives its names back"""
    case = Case()
    before, lost = case.names(), new_surface_region_id()
    row = RevisionMembership(sem_id=lost, revision=case.graph.head)
    row.members.extend(case.table.memberships[(next(r.sem_id for r in case.table.regions.values() if r.export_name == "wall"),
                                               case.graph.head)].members)
    case.table.memberships[(lost, case.graph.head)] = row
    found = case.reopened()
    check("F-11-22 the other names are there", found == before, found)


def nothing_overwritten():
    """a save after a failed read keeps what the file holds"""
    case = Case()
    history.save_to_document(case.facade)
    good = case.doc.FoamCADMetadata
    bad = good.replace('"profile_name": "openfoam"', '"profile_name": "from_elsewhere"', 1)
    case.doc.FoamCADMetadata = bad
    try:
        persistence.load_from_document(case.doc)
        check("control: that text cannot be read", False)
    except persistence.PersistenceError:
        check("control: that text cannot be read", True)
    persistence.save_to_document(case.doc, RegionTable())
    check("F-11-22 an empty table does not take its place", case.doc.FoamCADMetadata == bad, case.doc.FoamCADMetadata[:80])
    persistence.save_to_document(case.doc, case.table)
    check("F-11-22 nor does another one", case.doc.FoamCADMetadata == bad, case.doc.FoamCADMetadata[:80])
    case.doc.FoamCADMetadata = good
    persistence.save_to_document(case.doc, RegionTable())
    check("control: names that can be read are saved over", '"regions": []' in case.doc.FoamCADMetadata)


if is_main(__name__):
    watchdog(600)
    raise SystemExit(finish(deleted, named_and_undone, references, damaged_file, nothing_overwritten))
