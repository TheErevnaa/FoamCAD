# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-12-10 to F-12-12, F-12-14, F-12-15, F-12-19, F-4-6 (PLAN-038): what a parameter takes.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_param_input_check.py

Each fault has a control beside it that works before and after. Judged by [PASS]/[FAIL] lines.
"""
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import p38_param_drivers_check as base  # noqa: E402
from p38_param_drivers_check import Model, Quantity, check, close, mm  # noqa: E402


def refused(label, result, *words):
    return check(not result.succeeded and all(w in result.message for w in words),
                 "%s: refused and says why (%s)" % (label, "committed" if result.succeeded else result.message[:170]))


def deg(value):
    return Quantity(float(value), "deg")


def limits():
    """F-12-10"""
    model = Model()
    refused("a length with a minimum in degrees", model.run("PARAM.REGISTER", name="a", value=mm(10), minimum=deg(1)))
    refused("a length with a maximum in degrees", model.run("PARAM.REGISTER", name="a", value=mm(10), maximum=deg(90)))
    refused("a length with a default in degrees", model.run("PARAM.REGISTER", name="a", value=mm(10), default=deg(5)))
    result = model.run("PARAM.REGISTER", name="b", value=mm(10), minimum=Quantity(0.1, "cm"), maximum=mm(20))
    check(result.succeeded and abs(model.row("b")["minimum"] - 1.0) < 1e-9, "control: a minimum of 0.1 cm is 1 mm")
    result = model.run("PARAM.REGISTER", name="n", value=5, minimum=1, maximum=9)
    check(result.succeeded, "control: a number with plain limits")


def kinds():
    """F-12-11"""
    model = Model()
    box = model.box("Block")
    model.ok("PARAM.REGISTER", name="w", value=deg(45))
    refused("an angle on a length", model.run("PARAM.BIND.PROPERTY", parameter="w", object="Block", property="Length"),
            "angle", "length")
    check(abs(float(box.Length) - 40) < 1e-9, "and the length stands (%s)" % box.Length)
    cylinder = model.doc.addObject("Part::Cylinder", "Round")
    model.doc.recompute()
    result = model.run("PARAM.BIND.PROPERTY", parameter="w", object="Round", property="Angle")
    check(result.succeeded and abs(float(cylinder.Angle) - 45) < 1e-9, "control: an angle on an angle")
    model.ok("PARAM.REGISTER", name="n", value=25)
    result = model.run("PARAM.BIND.PROPERTY", parameter="n", object="Block", property="Length")
    check(result.succeeded and abs(float(box.Length) - 25) < 1e-9, "control: a plain number on a length")


def names():
    """F-12-12"""
    model = Model()
    refused("a parameter named lambda", model.run("PARAM.REGISTER", name="lambda", value=mm(5)), "lambda")
    model.ok("PARAM.REGISTER", name="width", value=mm(5))
    refused("a parameter renamed to if", model.run("PARAM.RENAME", parameter="width", new_name="if"), "if")
    check(model.run("PARAM.REGISTER", name="iffy", value=mm(5)).succeeded, "control: a parameter named iffy")


def formulas():
    """F-12-14, F-12-15"""
    model = Model()
    model.ok("PARAM.REGISTER", name="a", value=2)
    refused("a formula that gives infinity", model.run("PARAM.REGISTER", name="big", formula="a * 1e308 * 10"), "finite")
    for name, text, wanted in (("c", "2,5", 2.5), ("d", "a + 2,5", 4.5), ("g", "max(a, 7)", 7.0), ("f", "a * 2.5", 5.0)):
        result = model.run("PARAM.REGISTER", name=name, formula=text)
        has = model.row(name)["value"] if result.succeeded else result.message[:120]
        check(has == wanted, "%s%s is %g (%s)" % ("control: " if "," not in text or "(" in text else "", text, wanted, has))
    refused("1,2,3 as a formula", model.run("PARAM.REGISTER", name="h", formula="1,2,3"), "1,2,3")


def sketch():
    """F-4-6: a dimension that a parameter drives is not changed by hand (the next rebuild put it back)."""
    import Part
    import Sketcher

    model = Model()
    profile = model.doc.addObject("Sketcher::SketchObject", "Profile")
    for i, y in enumerate((0, 20)):
        profile.addGeometry(Part.LineSegment(FoamApp.Vector(0, y, 0), FoamApp.Vector(30, y, 0)), False)
        profile.addConstraint(Sketcher.Constraint("Distance", i, 30.0))
        profile.renameConstraint(i, "wide" if i == 0 else "free")
    model.doc.recompute()
    model.ok("PARAM.REGISTER", name="p", value=mm(40))
    model.ok("PARAM.BIND.SKETCH", parameter="p", object="Profile", constraint="wide")
    refused("a dimension with a parameter", model.run("CAD.SKETCH.CONSTRAINT.SET", sketch="Profile", constraint="wide",
                                                      value=mm(55)), "wide", "parameter")
    check(abs(profile.Constraints[0].Value - 40) < 1e-9, "and it stands at 40 (%g)" % profile.Constraints[0].Value)
    result = model.run("CAD.SKETCH.CONSTRAINT.SET", sketch="Profile", constraint="free", value=mm(55))
    check(result.succeeded and abs(profile.Constraints[1].Value - 55) < 1e-9,
          "control: a free dimension takes 55 (%s)" % (result.message or "")[:120])
    refused("scaling a line whose length a parameter drives", model.run("CAD.SKETCH.SCALE", sketch="Profile", geometry=[0],
                                                                      factor=2.0, centre=[mm(0), mm(0)]), "parameter")
    result = model.run("CAD.SKETCH.SCALE", sketch="Profile", geometry=[1], factor=2.0, centre=[mm(0), mm(0)])
    lengths = sorted(round(c.Value, 6) for c in profile.Constraints)
    check(result.succeeded and lengths == [40, 110], "control: scaling the free line (%s) %s" % (lengths, (result.message or "")[:120]))


def joint():
    """Beside F-12-1: an expression on the offset of a joint."""
    model = Model()
    for name in ("Base", "Lid"):
        model.ok("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(20), width=mm(20), height=mm(5))
    assembly = model.ok("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
    links = [c.identifier for c in model.ok("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=assembly, sources=[
        {"object": "Base", "name": "L_Base"}, {"object": "Lid", "name": "L_Lid"}]).created]
    model.ok("CAD.ASSEMBLY.GROUND", assembly=assembly, target=links[0])
    model.ok("CAD.ASSEMBLY.JOINT.CREATE", assembly=assembly, joint_type="Fixed", reference1=links[0], reference2=links[1],
             name="J")
    joint = next(o for o in model.doc.Objects if getattr(o, "JointType", "") == "Fixed")
    result = model.run("CAD.ASSEMBLY.JOINT.EDIT", assembly=assembly, joint=joint.Name, offset=mm(3))
    check(result.succeeded and abs(joint.Offset2.Base.z - 3) < 1e-9, "control: a free offset (%s)" % (result.message or "")[:120])
    model.drive(joint, "Offset2.Base.z", "12 mm")
    refused("the offset of a joint with an expression", model.run(
        "CAD.ASSEMBLY.JOINT.EDIT", assembly=assembly, joint=joint.Name, offset=mm(4)), "12 mm")
    check(abs(joint.Offset2.Base.z - 12) < 1e-9, "and it stands at 12 (%g)" % joint.Offset2.Base.z)


def datum():
    """Beside F-12-1: an expression on the offset of an attached datum."""
    model = Model()
    model.box("Block")
    plane = model.doc.getObject(model.ok("CAD.DATUM.CREATE", mode="offset", reference="Block.Face6",
                                         offset=mm(5)).created[0].identifier)
    result = model.run("CAD.DATUM.EDIT", target=plane.Name, distance=mm(2))
    check(result.succeeded, "control: a free attached plane moves (%s)" % (result.message or "")[:120])
    model.drive(plane, "AttachmentOffset.Base.z", "20 mm")
    refused("an attached plane with an expression", model.run("CAD.DATUM.EDIT", target=plane.Name, distance=mm(2)), "20 mm")


def csv():
    """F-12-19"""
    folder = Path(tempfile.mkdtemp(prefix="p38 csv "))
    try:
        for mark, label in ((b"\xef\xbb\xbf", "a file with the mark of Excel's CSV UTF-8"), (b"", "control: a file without it")):
            model = Model()
            path = folder / "table.csv"
            path.write_bytes(mark + "Gr\u00f6\u00dfe\tWert\nd\t12\n".encode("utf-8"))
            result = model.run("CAD.SPREADSHEET.IMPORT", path=str(path))
            sheets = [o for o in model.doc.Objects if o.TypeId == "Spreadsheet::Sheet"]
            has = sheets[0].getContents("A1") if sheets else result.message
            check(has.lstrip("'") == "Gr\u00f6\u00dfe", "%s: A1 is the text of the file (%r)" % (label, has))
            close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main():
    for part in (limits, kinds, names, formulas, sketch, joint, datum, csv):
        print(part.__name__, flush=True)
        try:
            part()
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % part.__name__)
        close()
    failures = base._failures
    print("\nRESULT: %s (%d failed)" % ("FAIL" if failures else "PASS", len(failures)))
    return 1 if failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
