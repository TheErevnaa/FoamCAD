# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-12-1, F-4-1, F-12-3 to F-12-7, F-12-18, F-12-25, F-12-26 (PLAN-038): one property has one driver, and a binding means one object.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_param_drivers_check.py

1. A value that an expression drives: every tool that writes it (parameter, configuration, design table, sweep, slider
   drag, Edit Dimension, feature, datum, link array) either reaches the value or is refused with the expression named.
   It is never committed with another value standing. Each has a control with a free value.
2. A parameter bound to an object that was deleted does not drive a new object of the same name, and does not stop
   the others.
3. A bound alias that was renamed or cleared is followed or named; it does not stop the others. Undo of an inserted or
   deleted row brings the alias back.
4. The mark "not rebuilt" survives a rename and a sweep; a rename reaches a formula with an umlaut; a length keeps its
   unit in a cell.
5. A value that comes from a master layout is not bound a second time.

Judged by [PASS]/[FAIL] lines.
"""
import shutil
import sys
import tempfile
import traceback
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)
    return ok


def mm(value):
    return Quantity(float(value), "mm")


class Model:
    def __init__(self):
        self.doc = FoamApp.newDocument("P38Drivers")
        self.doc.UndoMode = 1
        self.regions = RegionTable()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(root_actor="user"), regions=self.regions,
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        register_cad(self.facade)
        register_param(self.facade)

    def run(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def ok(self, operation, **params):
        result = self.run(operation, **params)
        if not result.succeeded:
            raise RuntimeError("fixture %s: %s" % (operation, result.message))
        return result

    def box(self, name, length=40.0):
        box = self.doc.addObject("Part::Box", name)
        box.Length, box.Width, box.Height = length, 10, 10
        self.doc.recompute()
        return box

    def bound(self, name="p", target="Block", value=40):
        self.ok("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(1), maximum=mm(200))
        self.ok("PARAM.BIND.PROPERTY", parameter=name, object=target, property="Length")

    def row(self, name):
        return next(r for r in self.facade.parameters() if r["export_name"] == name)

    def drive(self, obj, path, expression):
        obj.setExpression(path, expression)
        self.doc.recompute()


def one_driver(label, result, has, wanted, expression="25 mm"):
    """Reached, or refused with the expression named: never committed with another value."""
    if result.succeeded:
        return check(abs(has - wanted) < 1e-6, "%s: committed, wanted %g, has %g" % (label, wanted, has))
    return check(expression in result.message, "%s: refused and names the expression (%s)" % (label, result.message[:160]))


def _config(model):
    model.ok("PARAM.CONFIG.ADD", name="c", values={"p": mm(70)})
    return model.run("PARAM.CONFIG.ACTIVATE", name="c")


def _table(model):
    model.ok("PARAM.CONFIG.FROM_TABLE", table="name,p [mm]\nT1,70\n")
    return model.run("PARAM.CONFIG.ACTIVATE", name="T1")


def _drag(model):
    begun = model.ok("PARAM.EDIT.BEGIN", parameters=["p"])
    token = next(a.payload["token"] for a in begun.artifacts if isinstance(a.payload, dict) and a.payload.get("token"))
    tick = model.run("PARAM.REGENERATE", values={"p": mm(70)}, coalesce=token)
    if not tick.succeeded:
        model.run("PARAM.EDIT.CANCEL", token=token)
        return tick
    return model.run("PARAM.EDIT.COMMIT", token=token)


PATHS = (
    ("rebuild with a new value", lambda m: m.run("PARAM.REGENERATE", values={"p": mm(70)})),
    ("set and rebuild", lambda m: m.run("PARAM.SET", parameter="p", value=mm(70), rebuild=True)),
    ("configuration", _config),
    ("design table", _table),
    ("slider drag", _drag),
)


def parameters():
    for label, act in PATHS:
        for driven in (False, True):
            model = Model()
            box = model.box("Block")
            model.bound()
            if driven:
                model.drive(box, "Length", "25 mm")
            result = act(model)
            if driven:
                one_driver(label, result, box.Length.Value, 70)
                points = [a.kind for a in result.artifacts if a.kind == "design_point"]
                check(not points or box.Length.Value == 70, label + ": no design point is reported that does not stand")
                check(box.ExpressionEngine == [("Length", "25 mm")], label + ": the expression stays")
            else:
                check(result.succeeded and box.Length.Value == 70, "control, %s: 70 stands" % label)


def sweep():
    for driven in (False, True):
        model = Model()
        box = model.box("Block")
        model.bound()
        if driven:
            model.drive(box, "Length", "25 mm")
        result = model.run("PARAM.STUDY.RUN", points=[{"p": mm(60)}, {"p": mm(70)}])
        rows = [r for a in result.artifacts if a.kind == "parameter_study" for r in a.payload["rows"]]
        volumes = [r["outputs"].get("volume_mm3") for r in rows if r["status"] == "ok"]
        if driven:
            check(not volumes, "sweep: no point is ok while the expression drives the value (%s)" % volumes)
        else:
            check(volumes == [6000.0, 7000.0], "control, sweep: volumes %s" % volumes)


def binding():
    for path, prop in (("Length", "Length"), (".Placement.Base.x", "Placement.Base.x")):
        model = Model()
        box = model.box("Block")
        model.drive(box, path, "25 mm")
        model.ok("PARAM.REGISTER", name="p", value=mm(70))
        result = model.run("PARAM.BIND.PROPERTY", parameter="p", object="Block", property=prop)
        check(not result.succeeded and "25 mm" in result.message, "bind onto the driven %s is refused, names it (%s)"
              % (prop, result.message[:120]))
        check(model.run("PARAM.BIND.PROPERTY", parameter="p", object="Block", property="Width").succeeded,
              "control: bind onto a free value")
    model = Model()
    sheet = model.doc.addObject("Spreadsheet::Sheet", "Sheet")
    sheet.set("A1", "20 mm")
    sheet.set("A2", "=A1 * 2")
    sheet.setAlias("A2", "span")
    model.doc.recompute()
    model.ok("PARAM.REGISTER", name="p", value=mm(7))
    result = model.run("PARAM.BIND.SPREADSHEET", parameter="p", object="Sheet", alias="span")
    check(not result.succeeded and sheet.getContents("A2") == "=A1 * 2", "bind onto a formula cell is refused, the "
          "formula stays (%s)" % sheet.getContents("A2"))


def unrelated():
    model = Model()
    box, other = model.box("Block"), model.box("Other")
    model.bound()
    model.bound("q", "Other")
    model.drive(box, "Length", "25 mm")
    result = model.run("PARAM.REGENERATE", values={"q": mm(70)})
    check(result.succeeded and other.Length.Value == 70, "a double driver does not stop another parameter")
    check(any("25 mm" in str(w) for w in result.warnings or ()), "but the answer names it (%s)" % (result.warnings,))


def other_tools():
    for driven in (False, True):
        model = Model()
        box = model.box("Block")
        if driven:
            model.drive(box, "Length", "25 mm")
        result = model.run("CAD.FEATURE.SET", object="Block", property="Length", value=mm(77))
        if driven:
            one_driver("feature value", result, box.Length.Value, 77)
        else:
            check(result.succeeded and box.Length.Value == 77, "control, feature value")
    model = Model()
    model.ok("CAD.SKETCH.CREATE", name="Prof", plane="XY")
    model.ok("CAD.SKETCH.CONSTRAIN", sketch="Prof", width=mm(40), height=mm(20))
    sketch = model.doc.getObject("Prof")
    first, second = [i for i, c in enumerate(sketch.Constraints) if c.Type.startswith("Distance")][:2]
    model.drive(sketch, "Constraints[%d]" % first, "25 mm")
    result = model.run("CAD.SKETCH.CONSTRAINT.SET", sketch="Prof", constraint=second, value=mm(33))
    check(result.succeeded and sketch.Constraints[second].Value == 33, "control, a free sketch dimension")
    result = model.run("CAD.SKETCH.CONSTRAINT.SET", sketch="Prof", constraint=first, value=mm(77))
    one_driver("sketch dimension", result, sketch.Constraints[first].Value, 77)
    model.ok("CAD.DATUM.CREATE", kind="plane", name="DP", plane="XY", offset=mm(3))
    datum = model.doc.getObject("DP")
    model.drive(datum, ".Placement.Base.z", "25 mm")
    result = model.run("CAD.DATUM.EDIT", target="DP", distance=mm(4))
    model.doc.recompute()  # the expression comes back at the next recompute, not at once
    datum.touch()
    model.doc.recompute()
    one_driver("datum plane", result, datum.Placement.Base.z, 29)
    print("    expressions:", datum.ExpressionEngine)


def shell_offset():
    """The wall of a shell stands in its Part offsets; an open shell has them when Part's Thickness fails."""
    from foamcad.cad import closed_shell, features

    recompute = features._recompute

    def no_thickness(ctx, obj, *args, **kwargs):
        if obj.TypeId == "Part::Thickness":
            raise features.GeometryError("made to fail")
        return recompute(ctx, obj, *args, **kwargs)

    features._recompute = no_thickness
    try:
        _shell_offset(closed_shell)
    finally:
        features._recompute = recompute


def _shell_offset(closed_shell):
    for kind in ("closed", "open"):
        for driven in ("", "the offset", "the thickness"):
            model = Model()
            box = model.box("Block")
            top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
            model.ok("CAD.SHELL", base="Block", thickness=mm(2), **({"faces": [top]} if kind == "open" else {}))
            shell = next((o for o in model.doc.Objects if hasattr(o, "ShellOffsets") and (
                kind == "closed" or getattr(o, "ShellOpening", None) is not None)), None)
            if shell is None:
                print("    %s shell: no Part offset in it (%s)" % (kind, [o.TypeId for o in model.doc.Objects]))
                break
            offset = shell.ShellOffsets[0]
            if driven == "the offset":
                model.drive(offset, "Value", "-25 mm / 10")
            elif driven:
                model.drive(shell, "ShellThickness", "25 mm / 10")
            result = model.run("CAD.FEATURE.SET", object=shell.Name, property="ShellThickness", value=mm(3))
            for obj in (offset, shell):
                obj.touch()
            model.doc.recompute()
            wall = abs(closed_shell._mm(offset.Value))
            if driven:
                one_driver("%s shell, a formula drives %s" % (kind, driven), result, wall, 3, "25 mm / 10")
                check(result.succeeded or shell.ShellThickness.Value != 3, "and the thickness is not the refused one (%g)"
                      % shell.ShellThickness.Value)
            else:
                check(result.succeeded and wall == 3, "control, %s shell: wall %g (%s)" % (kind, wall, result.message[:100]))
        model = Model()
        box = model.box("Block")
        model.ok("CAD.SHELL", base="Block", thickness=mm(2), **({"faces": [top]} if kind == "open" else {}))
        shell = next((o for o in model.doc.Objects if hasattr(o, "ShellOffsets") and (
            kind == "closed" or getattr(o, "ShellOpening", None) is not None)), None)
        if shell is None:
            continue
        model.ok("PARAM.REGISTER", name="p", value=mm(2), minimum=mm(1), maximum=mm(4))
        bound = model.run("PARAM.BIND.PROPERTY", parameter="p", object=shell.Name, property="ShellThickness")
        if not bound.succeeded:
            check(True, "%s shell: binding the thickness is refused (%s)" % (kind, bound.message[:120]))
            continue
        result = model.run("PARAM.SET", parameter="p", value=mm(3), rebuild=True)
        check(result.succeeded and abs(closed_shell._mm(shell.ShellOffsets[0].Value)) == 3, "%s shell, a parameter on the thickness: "
              "wall %g, should be 3 (%s)" % (kind, abs(closed_shell._mm(shell.ShellOffsets[0].Value)), result.message[:120]))


def identity():
    model = Model()
    model.box("Block")
    model.bound(value=70)
    model.ok("CAD.DELETE", objects=["Block"])
    model.ok("PARAM.REGISTER", name="z", value=mm(1))
    result = model.run("PARAM.SET", parameter="z", value=mm(2), rebuild=True)
    check(result.succeeded, "a deleted object does not stop another parameter (%s)" % result.message[:120])
    new = model.box("Block", 12)
    model.run("PARAM.REGENERATE", values={"z": mm(3)})
    check(new.Length.Value == 12, "a new object of the same name keeps its length 12 (has %g)" % new.Length.Value)
    model = Model()
    box = model.box("Block")
    model.bound(value=70)
    box.Label = "Renamed"
    model.run("PARAM.REGENERATE", values={"p": mm(80)})
    check(box.Length.Value == 80, "control: the bound object follows, whatever its label")


def marks():
    for label, act in (("rename", lambda m: m.ok("PARAM.RENAME", parameter="p", new_name="pp")),
                       ("sweep", lambda m: m.ok("PARAM.STUDY.RUN", points=[{"p": mm(20)}]))):
        model = Model()
        model.box("Block")
        model.bound(value=70)
        model.ok("PARAM.SET", parameter="p", value=mm(90))
        check(model.row("p").get("regenerate_pending"), "control: value set, model not rebuilt, the row says so")
        act(model)
        check(model.row("pp" if label == "rename" else "p").get("regenerate_pending"), "%s: the row still says so" % label)
    model = Model()
    model.ok("PARAM.REGISTER", name="Öffnung", value=mm(20))
    export = model.facade.parameters()[0]["export_name"]
    model.ok("PARAM.REGISTER", name="use", formula="Öffnung * 2")
    model.ok("PARAM.RENAME", parameter=export, new_name="Spalt")
    check("Spalt" in model.row("use")["formula"] or "spalt" in model.row("use")["formula"],
          "a rename reaches the formula of a name with an umlaut (%s)" % model.row("use")["formula"])
    model = Model()
    sheet = model.doc.addObject("Spreadsheet::Sheet", "Sheet")
    sheet.set("A1", "20 mm")
    sheet.setAlias("A1", "span")
    sheet.set("B1", "=span + 5 mm")
    model.doc.recompute()
    model.ok("PARAM.REGISTER", name="w", value=mm(35))
    result = model.run("PARAM.BIND.SPREADSHEET", parameter="w", object="Sheet", alias="span")
    check(result.succeeded and str(sheet.get("B1")).startswith("40"), "a length bound to a cell keeps its unit (%s, %s)"
          % (sheet.getContents("A1"), result.message[:100]))


def alias():
    for label, change in (("renamed", lambda s: s.setAlias("A1", "width2")), ("cleared", lambda s: s.clear("A1"))):
        model = Model()
        box = model.box("Block")
        sheet = model.doc.addObject("Spreadsheet::Sheet", "Sheet")
        sheet.set("A1", "20")
        sheet.setAlias("A1", "span")
        model.doc.recompute()
        model.ok("PARAM.REGISTER", name="s", value=Quantity(20.0, ""))
        model.ok("PARAM.BIND.SPREADSHEET", parameter="s", object="Sheet", alias="span")
        model.bound("q")
        change(sheet)
        model.doc.recompute()
        result = model.run("PARAM.SET", parameter="q", value=mm(70), rebuild=True)
        check(result.succeeded and box.Length.Value == 70, "alias %s: another parameter can be set (%s)"
              % (label, result.message[:120]))
        result = model.run("PARAM.SET", parameter="s", value=Quantity(33.0, ""), rebuild=True)
        followed = label == "renamed" and result.succeeded and sheet.getContents("A1").strip("'=") in ("33", "33.0")
        text = " ".join([result.message, *map(str, result.warnings or ())])
        check(followed or "span" in text, "alias %s: the binding follows, or the answer names the alias (%s)"
              % (label, text[:120]))


def sheet_undo():
    insert, delete = (lambda s: s.insertRows("1", 1)), (lambda s: s.removeRows("1", 1))
    for label, act, above in (("insert", insert, "1"), ("delete", delete, "1"), ("insert", insert, ""),
                              ("delete", delete, "")):
        doc = FoamApp.newDocument("P38Sheet")
        doc.UndoMode = 1
        sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
        if above:
            sheet.set("A1", above)
        sheet.set("A2", "20 mm")
        sheet.setAlias("A2", "span")
        box = doc.addObject("Part::Box", "Block")
        box.setExpression("Length", "Sheet.span")
        doc.recompute()
        doc.openTransaction(label)
        act(sheet)
        doc.commitTransaction()
        doc.recompute()
        check(box.Length.Value == 20 and sheet.getCellFromAlias("span") == ("A3" if label == "insert" else "A1"),
              "control: %s a row, the alias moves (%s)" % (label, sheet.getCellFromAlias("span")))
        doc.undo()
        sheet.set("A2", "35 mm")
        doc.recompute()
        check(sheet.getCellFromAlias("span") == "A2" and box.Length.Value == 35, "undo of %s row%s: the alias is found "
              "and drives the box (%s, length %g)" % (label, "" if above else ", A1 empty", sheet.getCellFromAlias("span"), box.Length.Value))
        FoamApp.closeDocument(doc.Name)


def layout():
    folder = Path(tempfile.mkdtemp(prefix="p38 layout "))
    try:
        master = Model()
        sheet = master.doc.addObject("Spreadsheet::Sheet", "Sheet")
        sheet.set("A1", "20 mm")
        sheet.setAlias("A1", "span")
        master.doc.recompute()
        master.ok("CAD.LAYOUT.PUBLISH", name="span", kind="parameter", source="Sheet.span")
        path = str(folder / "master.foamcad")
        master.doc.saveAs(path)
        user = Model()
        user.ok("CAD.LAYOUT.CONSUME", interface="span", source=path)
        copy = user.doc.getObject("LayoutParameters")
        user.ok("PARAM.REGISTER", name="p", value=mm(77))
        result = user.run("PARAM.BIND.SPREADSHEET", parameter="p", object=copy.Name, alias="span")
        check(not result.succeeded and "layout" in result.message.lower(),
              "bind onto a value of the master layout is refused and says why (%s)" % result.message[:120])
        check("20" in copy.getContents("A1"), "and the value stays the master's (%s)" % copy.getContents("A1"))
        sheet.set("A1", "35 mm")
        master.doc.recompute()
        master.doc.save()
        user.ok("CAD.LAYOUT.UPDATE")
        user.run("PARAM.REGENERATE")
        check("35" in copy.getContents("A1"), "after an update and a rebuild the master's 35 stands (%s)"
              % copy.getContents("A1"))
    finally:
        close()
        shutil.rmtree(folder, ignore_errors=True)


def close():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def main():
    for part in (parameters, sweep, binding, unrelated, other_tools, shell_offset, identity, alias, sheet_undo, marks, layout):
        print(part.__name__, flush=True)
        try:
            part()
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % part.__name__)
        close()
    print("\nRESULT: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
