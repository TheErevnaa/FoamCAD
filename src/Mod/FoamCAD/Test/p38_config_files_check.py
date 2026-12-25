# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-12-22, -23, -28, -29 (PLAN-038): configurations over undo, files, assemblies, studies and both suppress commands.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_config_files_check.py

The model of p38_config_suppression_check: 12000 mm3 with the Pull, 8000 without. An older file has neither the ids of
the suppressed features nor the record of what the configurations suppressed. Judged by [PASS]/[FAIL] lines.
"""
import json
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

from p38_config_suppression_check import FULL, PLAIN, Part, history as undo_history  # noqa: E402
from p38_param_drivers_check import Model, close, mm  # noqa: E402

from foamcad.cad import history, occurrence_config  # noqa: E402
from foamcad.facade.envelope import EntityRef  # noqa: E402
from foamcad.param import configs  # noqa: E402
from foamcad.param.registry import registry_of  # noqa: E402
from foamcad.revision import persistence  # noqa: E402

_failures = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)


def state(part):
    registry = registry_of(part.regions)
    return (part.volume, registry.active_configuration, [(r["name"], tuple(r["suppressed"])) for r in
                                                        registry.configurations], registry.config_suppressed)


def undo():
    steps = (("PARAM.CONFIG.ACTIVATE", {"name": "K1"}), ("PARAM.CONFIG.ACTIVATE", {"name": "K2"}),
             ("PARAM.CONFIG.UPDATE", {"name": "K2", "suppressed": []}),
             ("PARAM.CONFIG.UPDATE", {"name": "K2", "suppressed": None}),
             ("PARAM.CONFIG.FROM_TABLE", {"table": "name,suppressed\nK2,\n"}),
             ("PARAM.CONFIG.UPDATE", {"name": "K2", "suppressed": None}),
             ("PARAM.CONFIG.DELETE", {"name": "K1"}), ("PARAM.CONFIG.DELETE", {"name": "K2"}),
             ("CAD.FEATURE.SUPPRESS", {"suppressed": True}), ("DIRECT.STACK.SUPPRESS", {"suppressed": False}),
             ("DIRECT.STACK.SUPPRESS", {"suppressed": True}), ("CAD.FEATURE.SUPPRESS", {"suppressed": False}))
    part = Part()
    states = [state(part)]
    for name, params in steps:
        if name.endswith(".SUPPRESS"):
            params = {**params, "object" if name.startswith("CAD") else "target": part.pull.Name}
        elif params.get("suppressed", 1) is None:
            params = {**params, "suppressed": [part.pull.Name]}
        part.ok(name, **params)
        states.append(state(part))
    for index in range(len(steps) - 1, -1, -1):
        part.ok("DOC.HISTORY.UNDO")
        check(state(part) == states[index], "undo of %s %s: %s" % (*steps[index], state(part)))
    for index in range(len(steps)):
        part.ok("DOC.HISTORY.REDO")
        check(state(part) == states[index + 1], "redo of %s %s: %s" % (*steps[index], state(part)))


def reopened(part, path, older):
    """*part* saved, closed and opened again; *older*: as a file that 1.1.6 wrote."""
    persistence.save_to_document(part.doc, part.regions)
    if older:
        payload = json.loads(getattr(part.doc, persistence.DOCUMENT_PROPERTY))
        del payload["parameters"]["config_suppressed"]
        for row in payload["parameters"]["configurations"]:
            row.pop("suppressed_ids", None)
        setattr(part.doc, persistence.DOCUMENT_PROPERTY, json.dumps(payload))
    name = part.pull.Name
    part.doc.saveAs(str(path))
    FoamApp.closeDocument(part.doc.Name)
    doc = FoamApp.openDocument(str(path))
    new = Part.__new__(Part)
    Model.__init__(new)
    FoamApp.closeDocument(new.doc.Name)
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Facade
    from foamcad.revision import OperationJournal, RevisionGraph
    handlers = new.facade._handlers
    new.doc, new.regions = doc, persistence.load_from_document(doc)
    new.facade = Facade(document=doc, graph=RevisionGraph(root_actor="user"), regions=new.regions,
                        capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
    for key, handler in {**handlers, **undo_history.HANDLERS, **part.facade._handlers}.items():
        new.facade.register(key, handler)
    doc.UndoMode = 1
    new.pull = doc.getObject(name)
    return new


def pull_again(part, distance):
    box = part.doc.getObject("Block")
    top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
    part.ok("DIRECT.PULL.PLANAR", base="Block", faces=[top], distance=mm(distance))
    part.pull = next(o for o in part.doc.Objects if hasattr(o, "Suppressed"))


def files():
    folder = Path(tempfile.mkdtemp(prefix="p38 configs "))
    for older in (False, True):
        kind = "older file" if older else "file"
        part = reopened(Part(), folder / ("a%d.foamcad" % older), older)
        notes = registry_of(part.regions).config_notes
        check(part.volume == PLAIN and not notes, "%s, K2 active: opened as it was, no notice (%s, %s)"
              % (kind, part.volume, notes))
        part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[])
        check(part.volume == FULL, "%s, unticked: the Pull is back (%s)" % (kind, part.volume))
        part.ok("DOC.HISTORY.UNDO")
        part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
        check(part.volume == FULL, "%s, undo, then K1 (%s)" % (kind, part.volume))
        close()

        part = reopened(Part(), folder / ("b%d.foamcad" % older), older)
        name = part.pull.Name
        part.doc.removeObject(name)
        part.doc.recompute()
        pull_again(part, 2)
        result = part.ok("PARAM.CONFIG.ACTIVATE", name="K2")
        check(part.pull.Name == name and part.volume == 9600 and any("deleted" in w for w in result.warnings),
              "%s, Pull deleted, a new one with its name: stays (%s, %s)" % (kind, part.volume, list(result.warnings)))
        close()

        part = Part()
        part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[])
        part.pull.Suppressed = True  # what 1.1.6 left, or the user did
        part.doc.recompute()
        part = reopened(part, folder / ("c%d.foamcad" % older), older)
        notes = registry_of(part.regions).config_notes
        check(part.volume == PLAIN and (len(notes) == 1 and part.pull.Label in notes[0] and "K2" in notes[0]
                                        if older else not notes),
              "%s, suppressed but not listed: opened as it was, %s (%s, %s)"
              % (kind, "named" if older else "no notice", part.volume, notes))
        part.ok("CAD.FEATURE.SUPPRESS", object=part.pull.Name, suppressed=False)
        check(part.volume == FULL, "%s, Unsuppress Feature brings it back (%s)" % (kind, part.volume))
        close()
    shutil.rmtree(folder, ignore_errors=True)


def occurrences():
    part = Part()
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    for name, want in (("K2", PLAIN), ("K1", FULL)):
        has = round(occurrence_config.evaluate(part.pull, name, part.regions)["volume"], 3)
        check(has == want, "an assembly occurrence that uses %s: %s" % (name, has))
    check(part.volume == FULL and part.row_of("K2") == [part.pull.Name], "the part itself is unchanged")
    part.doc.removeObject(part.pull.Name)
    part.doc.recompute()
    pull_again(part, 2)
    has = round(occurrence_config.evaluate(part.pull, "K2", part.regions)["volume"], 3)
    check(has == 9600, "a new Pull with the old name, occurrence that uses K2: %s" % has)


def studies():
    for by_hand in (False, True):
        part = Part()
        part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
        if by_hand:
            part.ok("CAD.FEATURE.SUPPRESS", object=part.pull.Name, suppressed=True)
        before = part.pull.Suppressed, part.pull.Shape.isNull(), history.reasons(part.pull)
        result = part.ok("PARAM.STUDY.RUN", points=[{"p": mm(2)}], configurations=["K1", "K2"], measures=["volume"])
        rows = next(a.payload for a in result.artifacts if "rows" in a.payload)["rows"]
        after = part.pull.Suppressed, part.pull.Shape.isNull(), history.reasons(part.pull)
        check(before == after and [r["status"] for r in rows] == ["ok", "ok"],
              "study%s: %s; the model is as before (%s)" % (", Pull suppressed in the tree" if by_hand else "",
                                                             [r["outputs"] for r in rows], after))
        close()


def two_kinds():
    part = Part()
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    part.ok("CAD.FEATURE.SUPPRESS", object=part.pull.Name, suppressed=True)
    part.ok("DIRECT.STACK.SUPPRESS", target=part.pull.Name, suppressed=True)
    check(part.volume == PLAIN, "suppressed with both commands (%s)" % part.volume)
    part.ok("DIRECT.STACK.SUPPRESS", target=part.pull.Name, suppressed=False)
    check(part.volume == FULL, "one of them brings it back (%s)" % part.volume)
    part.ok("CAD.FEATURE.SUPPRESS", object=part.pull.Name, suppressed=True)
    part.ok("PARAM.CONFIG.ACTIVATE", name="K2")
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    check(part.volume == FULL, "suppressed in the tree, then K2, then K1 (%s)" % part.volume)


def fillet():
    model = Part()
    box = model.box("Second")
    model.ok("CAD.FILLET", base="Second", edges=[1], radius=mm(2))
    blend = next(o for o in model.doc.Objects if o.TypeId == "Part::Fillet")
    volume = round(blend.Shape.Volume, 3)
    model.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[blend.Name])
    check(blend.Shape.isNull(), "K2 suppresses a fillet")
    model.ok("CAD.FEATURE.SUPPRESS", object=blend.Name, suppressed=False)
    check(round(blend.Shape.Volume, 3) == volume and not history._bypass_record(blend) and not box.Visibility,
          "Unsuppress Feature brings it back whole (%s)" % blend.Shape.Volume)
    model.ok("CAD.FEATURE.SUPPRESS", object=blend.Name, suppressed=True)
    model.ok("PARAM.CONFIG.ACTIVATE", name="K2")
    model.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    check(not blend.Shape.isNull() and round(blend.Shape.Volume, 3) == volume, "suppressed in the tree, K2, K1")


def dead_entry():
    part = Part()
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    name = part.pull.Name
    part.doc.removeObject(name)
    part.doc.recompute()
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[name], properties={"description": "x"})
    check(part.row_of("K2") == [name], "a row with a deleted feature can be edited (%s)" % part.row_of("K2"))
    pull_again(part, 2)
    check([r["suppressed"] for r in configs.rows(part.regions, part.doc)] == [[], []],
          "the grid does not tick the new Pull")
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[name])
    part.ok("PARAM.CONFIG.ACTIVATE", name="K2")
    check(part.volume == PLAIN, "ticked by the user, the new Pull is suppressed (%s)" % part.volume)


def tables():
    part = Part()
    part.ok("PARAM.REGISTER", name="w", value=mm(20))
    part.ok("PARAM.BIND.PROPERTY", parameter="w", object="Block", property="Width")
    part.ok("PARAM.CONFIG.FROM_TABLE", table="name;w\nK2;12,5 mm")
    check(part.volume == 5000, "a table that changes the active configuration changes the model (%s)" % part.volume)
    before = state(part)
    for label, table in (("a cell more than the header", "name,w [mm]\nK2,2,5"),
                         ("a column twice", "name;w;w\nK2;5 mm;6 mm"),
                         ("a size that does not rebuild", "name;w\nK3;5 mm\nK2;-3 mm")):
        result = part.run("PARAM.CONFIG.FROM_TABLE", table=table)
        check(not result.succeeded and state(part) == before and part.doc.getObject("Block").Width.Value == 12.5,
              "%s: refused, nothing changed (%s)" % (label, result.message))
    part.ok("DOC.HISTORY.UNDO")
    check(part.volume == PLAIN, "undo of the table (%s)" % part.volume)
    part.ok("DOC.HISTORY.REDO")
    check(part.volume == 5000, "redo of the table (%s)" % part.volume)


def place():
    """F-12-27: needs the PartDesign core that saves the place of a suppressed primitive."""
    part = Part()
    body = part.doc.addObject("PartDesign::Body", "Body")
    body.newObject("PartDesign::AdditiveBox", "Base").Height = 10
    boss = body.newObject("PartDesign::AdditiveCylinder", "Boss")
    boss.Placement.Base = FoamApp.Vector(5, 5, 10)
    part.doc.recompute()
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[part.pull.Name, "Boss"])
    result = part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    check(tuple(boss.Placement.Base) == (5, 5, 10) and not result.warnings,
          "a primitive suppressed by K2 comes back at its place (%s, %s)" % (boss.Placement.Base, result.warnings))
    part.ok("PARAM.CONFIG.ACTIVATE", name="K2")
    if hasattr(boss, "SuppressedPlacement"):
        boss.SuppressedPlacement = []  # as in a file of 1.1.6
    result = part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    check(sum("without the place of Boss" in w for w in result.warnings) == 1,
          "a place the file did not keep: told once (%s)" % list(result.warnings))


def remade():
    """A command that deletes a feature and makes it again under its name keeps it (`targets.follow_remade`)."""
    part = Part()
    part.box("Second")
    part.ok("CAD.FILLET", base="Second", edges=[1], radius=mm(2))
    name = next(o for o in part.doc.Objects if o.TypeId == "Part::Fillet").Name
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[part.pull.Name, name])
    old = part.doc.getObject(name).ID

    def again(ctx):
        doc = ctx.document
        blend = doc.getObject(name)
        base, edges = blend.Base, blend.Edges
        doc.removeObject(name)
        blend = doc.addObject("Part::Fillet", name)
        blend.Base, blend.Edges = base, edges
        doc.recompute()
        ctx.modified.append(EntityRef("object", name))

    handlers = part.facade._handlers
    kept = handlers["CAD.FEATURE.SUPPRESS"]
    handlers["CAD.FEATURE.SUPPRESS"] = again  # any command: only what it does to the document counts
    part.ok("CAD.FEATURE.SUPPRESS", object=name, suppressed=False)
    handlers["CAD.FEATURE.SUPPRESS"] = kept
    check(part.doc.getObject(name).ID != old, "control: another object has the name")
    result = part.ok("PARAM.CONFIG.ACTIVATE", name="K2")
    check(history.suppressed_state(part.doc.getObject(name)) and not any("deleted" in w for w in result.warnings),
          "a feature a command made again is still suppressed by K2 (%s)" % list(result.warnings))
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    check(not history.suppressed_state(part.doc.getObject(name)), "and K1 brings it back")


def main():
    for step in (undo, files, occurrences, studies, two_kinds, fillet, dead_entry, tables, place, remade):
        print(step.__name__, flush=True)
        try:
            step()
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % step.__name__)
        close()
    print("\nRESULT: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
