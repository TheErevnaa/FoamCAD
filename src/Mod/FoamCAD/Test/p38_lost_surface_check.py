# SPDX-License-Identifier: LGPL-2.1-or-later
"""A named surface that has lost all its faces is marked so, stays so, and the FoamMesh hand-over names it (F-11-24).

Run: Distribution/run_checks.py --filter p38_lost_surface_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.revision import persistence  # noqa: E402

LOST = ("unmapped", "invalidated")


def block(hole=True):
    box = Part.makeBox(200, 100, 100)
    return box.cut(Part.makeCylinder(15, 200, V(50, -50, 50), V(0, 1, 0))) if hole else box


def curved(face):
    return type(face.Surface).__name__ == "Cylinder"


class Duct(Model):
    """A box with a hole from a STEP file, its faces named; `again` reads the file with another shape in it."""

    def __init__(self, rest=True):
        super().__init__("Duct")
        self.path = os.path.join(tempfile.mkdtemp(), "duct.step")
        block().exportStep(self.path)
        self.must("DOC.IMPORT.STEP", path=self.path)
        self.body = next(o.Name for o in self.doc.Objects if hasattr(o, "Shape") and o.Shape.Solids)
        self.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=[self.body])
        for name, x in (("inlet", 0), ("outlet", 200)):
            self.must("SEM.SURFACE.CREATE", name=name, role=name, members=self.faces(self.body, lambda c, f: abs(c.x - x) < 1e-6))
        self.must("SEM.SURFACE.CREATE", name="pipe", role="wall", members=self.faces(self.body, lambda c, f: curved(f)))
        if rest:
            self.must("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=[self.body])

    def again(self, hole=False):
        block(hole).exportStep(self.path)
        return self.must("DOC.REIMPORT.STEP", target=self.body)

    def must(self, command, **params):
        result = self.run(command, **params)
        if not (result.succeeded or result.needs_review):   # done, with names to look at
            raise RuntimeError("%s: %s" % (command, result.message))
        return result

    def state(self, name):
        return state(self.table, self.graph.head, name)


def state(table, head, name):
    region = table.find_by_export_name(name)
    row = table.memberships.get((region.sem_id, head))
    return (len(row.members) if row else 0, row.status.value if row else "absent", region.review_state.value)


def named(result):
    return "pipe" in str(result.message) and "no faces" in str(result.message)


def lost():
    """re-import without the hole: marked, and it stays marked"""
    case = Duct()
    check("control: named", case.state("pipe") == (1, "current", "unreviewed"), case.state("pipe"))
    case.again()
    check("the surface is marked", case.state("pipe") == (0, *LOST), case.state("pipe"))
    check("the others keep their faces", [case.state(n)[:2] for n in ("inlet", "outlet", "wall")]
          == [(1, "current"), (1, "current"), (4, "current")], [case.state(n) for n in ("inlet", "outlet", "wall")])
    case.must("SEM.RENAME.DISPLAY", region=case.region("inlet"), name="Inlet A")
    case.must("CAD.PRIMITIVE.CREATE", kind="box")
    check("still marked after a rename and a new body", case.state("pipe") == (0, *LOST), case.state("pipe"))
    row = next(r for r in case.facade.named_regions() if r["display_name"] == "pipe")
    check("the panel's row says so", (row["membership_status"], row["review_state"]) == LOST, row)
    history.save_to_document(case.facade)
    path = os.path.join(tempfile.mkdtemp(), "lost.foamcad")
    case.doc.saveAs(path)
    case.close()
    doc = FoamApp.openDocument(path)
    graph, _journal = history.load_from_document(doc)
    got = state(persistence.load_from_document(doc), graph.head, "pipe")
    check("still marked after save and reopen", got == (0, *LOST), got)


def undone():
    """undo and redo of the re-import"""
    case = Duct()
    case.again()
    case.must("DOC.HISTORY.UNDO")
    check("undo gives the faces back", case.state("pipe") == (1, "current", "unreviewed"), case.state("pipe"))
    case.must("DOC.HISTORY.REDO")
    check("redo marks it again", case.state("pipe") == (0, *LOST), case.state("pipe"))


def handed_over():
    """the hand-over names the surface; nothing is written"""
    case = Duct()
    result, written = handoff(case)
    check("control: the hand-over with all faces", result.succeeded and {s["name"] for s in written["surfaces"]}
          == {"inlet", "outlet", "pipe", "wall"}, result.message)
    case.again()
    result, written = handoff(case)
    check("refused, and the surface is named", not result.succeeded and named(result), result.message)
    check("nothing is written", written == {}, sorted(written))
    dry = case.run("PUB.FOAMMESH_SECTION", dry_run=True)
    found = [f for a in dry.artifacts if a.kind == "foammesh_section" for f in a.payload["validation"]["findings"]]
    check("the check without files finds it too", [f["severity"] for f in found if f["code"] == "EMPTY_SURFACES"]
          == ["blocking"] and any("pipe" in f["message"] for f in found), found)


def taken_up():
    """what the person can do about it: other faces, or no surface"""
    case = Duct(rest=False)
    case.again()
    sid = case.region("pipe")
    answer = case.run("SEM.REVIEW.RESOLVE", region=sid, decision="accept")
    check("a surface without faces cannot be accepted", not answer.succeeded and named(answer), answer.message)
    check("and is as it was", case.state("pipe") == (0, *LOST), case.state("pipe"))
    top = case.faces(case.body, lambda c, f: abs(c.z - 100) < 1e-6)
    case.must("SEM.SURFACE.ADD_MEMBER", region=sid, members=top)
    check("with new faces it is current again", case.state("pipe")[:2] == (1, "current"), case.state("pipe"))
    case.must("SEM.REVIEW.RESOLVE", region=sid, decision="accept")
    check("and can be accepted", case.state("pipe") == (1, "current", "reviewed_ok"), case.state("pipe"))
    case.must("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=[case.body])
    result, written = handoff(case)
    check("handed over", result.succeeded and "pipe" in {s["name"] for s in written.get("surfaces", ())},
          (result.message, [case.state(r.export_name) + (r.export_name,) for r in case.table.regions.values()]))
    case = Duct()
    case.again()
    case.must("SEM.REGION.DELETE", regions=[case.region("pipe")])
    result, _written = handoff(case)
    check("deleted, the hand-over goes on", result.succeeded, result.message)


def rule():
    """a rule for the remaining faces that finds none is no fault of the model"""
    case = Duct(rest=False)
    case.must("SEM.REGION.DELETE", regions=[case.region("pipe")])
    case.must("SEM.SURFACE.CREATE", name="sides", role="wall",
              members=case.faces(case.body, lambda c, f: 1 < c.x < 199 and not curved(f)))
    case.must("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=[case.body])
    check("control: the rule found the hole", case.state("wall") == (1, "current", "unreviewed"), case.state("wall"))
    case.again()
    result, written = handoff(case)
    findings = [(f["code"], f["severity"]) for f in written.get("validation", {}).get("findings", ())]
    check("handed over, with the name to look at", result.needs_review, result.message)
    check("with a word about the empty rule", ("EMPTY_SURFACES", "warning") in findings, (findings, case.state("wall")))
    case.again(hole=True)
    check("the hole is back, and the rule has it", case.state("wall") == (1, "current", "unreviewed"), case.state("wall"))


if is_main("p38_lost_surface_check"):
    watchdog(400)
    code = finish(lost, undone, handed_over, taken_up, rule)
    sys.stdout.flush()
    os._exit(code)
