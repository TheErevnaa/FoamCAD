# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 N9-06b: output validation and fallbacks for Shell, Thicken, booleans and the offscreen save-picture guard.

Native (FoamCADCmd), API route: facade commands over a fresh document. Every row is one historical or
degenerate case; a result is accepted only if it is non-null, holds a solid, is valid and not inside out
(`foamcad.cad.safe_solid.validate_result`); a refusal must name the operands/faces and leave the document
object list unchanged.  Rows marked [GAP] are findings that need a file this agent does not own; they print
INFO and do not fail the check.

Run:  FoamCADCmd Test/w1_output_validation_check.py   (or run.sh N9-06b checks w1_output_validation <out>)
"""
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402

import Part  # noqa: E402

HERE = Path(__file__).resolve().parents[1]
from foamcad.cad import fuzzy_boolean  # noqa: E402
from foamcad.cad.safe_solid import InvalidResultError, failed_subshapes, validate_result  # noqa: E402


def names(env):
    return sorted(o.Name for o in env.doc.Objects)


def refused_clean(env, label, command, fragment=None, **params):
    """The command is refused with a message (naming `fragment`) and the object list is unchanged."""
    before = names(env)
    r = env.run(command, quiet=True, **params)
    ok = (not r.succeeded) and names(env) == before and (fragment is None or fragment in r.message)
    return check(ok, f"{label}: refused, model unchanged ({r.message[:100]})")


def committed_valid(env, label, command, solids=None, **params):
    r = env.run(command, quiet=True, **params)
    if not check(r.succeeded, f"{label}: committed ({r.message[:80]})"):
        return None
    obj = env.last(r)
    try:
        validate_result(obj.Shape, label, solids=solids, min_solids=1)
        good = True
    except InvalidResultError as exc:
        good = False
        print(f"    {exc}")
    check(good, f"{label}: result is a valid, non-inverted solid")
    return obj


print("[1] validate_result / failed_subshapes")
box = Part.makeBox(10, 10, 10)
check(validate_result(box, "box", solids=1) is box, "a box passes")
for label, shape in (
        ("a null shape", Part.Shape()),
        ("an empty compound", Part.Compound([])),
        ("an inside-out solid", box.copy().reversed()),
        ("a wrong solid count", Part.Compound([box, Part.makeBox(1, 1, 1, V(50, 0, 0))])),
):
    try:
        validate_result(shape, label, solids=1)
        check(False, f"{label} is refused")
    except InvalidResultError as exc:
        check(True, f"{label} is refused: {str(exc)[:70]}")
bow = Part.Face(Part.makePolygon([V(0, 0, 0), V(10, 10, 0), V(10, 0, 0), V(0, 10, 0), V(0, 0, 0)]))
if not bow.isValid():
    try:
        validate_result(bow, "bow-tie face")
        check(False, "an invalid face is refused")
    except InvalidResultError as exc:
        check(bool(exc.failed) and "Face1" in str(exc), f"an invalid face is refused and located: {exc}")
    check(failed_subshapes(bow)[:1] == ["Face1"], "failed_subshapes names Face1")
else:
    check(True, "bow-tie face is valid on this kernel (row skipped)")

print("[2] fuzzy boolean results are validated, in compute and on re-execution")
far, big = Part.makeBox(5, 5, 5, V(100, 0, 0)), Part.makeBox(50, 50, 50, V(-20, -20, -20))
for op, tool in (("Common", far), ("Cut", big)):
    try:
        fuzzy_boolean.compute(box, [tool], op, 0.001, True)
        check(False, f"fuzzy {op} with an empty result is refused")
    except InvalidResultError as exc:
        check("no solid" in str(exc), f"fuzzy {op} with an empty result is refused: {exc}")
notes = []
shape = fuzzy_boolean.compute(box, [Part.makeBox(5, 5, 5, V(5, 5, 5))], "Cut", 0.001, True, notes)
check(len(shape.Solids) == 1 and close(shape.Volume, 875.0, 1e-6) and notes == [],
      f"a normal fuzzy Cut is valid with no fallback note (V {shape.Volume:g})")
env = Env("W1Fuzzy")
env.box("A", 10, 10, 10)
env.box("T", 5, 5, 5, at=(8, 8, 8))
r = env.run("CAD.BOOLEAN.CUT", base="A", tool="T", name="C", merge_gap=mm(0.001), refine=True)
if check(r.succeeded, "fuzzy Cut commits"):
    feature = env.doc.C
    good = feature.Shape.Volume
    env.doc.T.Placement.Base = V(200, 0, 0)  # the tool leaves: the Cut is now a no-op, still a valid solid
    env.doc.recompute()
    check(feature.isValid() and close(feature.Shape.Volume, 1000.0, 1e-6), "a Cut whose tool left re-executes to the base")
    env.doc.T.Placement.Base = V(-20, -20, -20)
    env.doc.T.Length, env.doc.T.Width, env.doc.T.Height = 60, 60, 60  # tool swallows the base: empty Cut
    env.doc.recompute()
    check(not feature.isValid(), "a Cut that now removes everything leaves the feature invalid, not silently empty")
    check(abs(feature.Shape.Volume) > 0.0, "the feature keeps its last good shape for the user to fix the cause")

print("[3] boolean degeneracies through the facade (model unchanged on refusal)")
env = Env("W1Bool")
env.box("A", 10, 10, 10)
env.box("Far", 5, 5, 5, at=(100, 0, 0))
env.box("Big", 50, 50, 50, at=(-20, -20, -20))
env.box("Twin", 10, 10, 10)
env.box("Touch", 10, 10, 10, at=(10, 0, 0))
env.box("Slim", 10, 10, 10, at=(10.0000001, 0, 0))
for gap in (None, 0.001):
    extra = {"merge_gap": mm(gap)} if gap else {}
    tag = f"gap {gap}" if gap else "no gap"
    # BUG-4544: an empty common is refused in Subtract's words ("Far does not overlap A ..."), before any boolean
    refused_clean(env, f"Common of disjoint solids ({tag})", "CAD.BOOLEAN.COMMON", "does not overlap",
                  base="A", tool="Far", name="R", **extra)
    refused_clean(env, f"Cut that removes everything ({tag})", "CAD.BOOLEAN.CUT", "no solid",
                  base="A", tool="Big", name="R", **extra)
    refused_clean(env, f"Cut of a solid by its twin ({tag})", "CAD.BOOLEAN.CUT", "no solid",
                  base="A", tool="Twin", name="R", **extra)
touch = committed_valid(env, "Fuse of two boxes sharing a face, refined", "CAD.BOOLEAN.FUSE", solids=1,
                        base="A", tool="Touch", name="F1", refine=True)
if touch is not None:
    check(close(touch.Shape.Volume, 2000.0, 1e-6) and len(touch.Shape.Faces) == 6,
          f"shared-face fuse merges to one box (V {touch.Shape.Volume:g}, {len(touch.Shape.Faces)} faces)")
slim = committed_valid(env, "Fuse across a 1e-7 mm gap with merge_gap", "CAD.BOOLEAN.FUSE", solids=1,
                       base="A", tool="Slim", name="F2", merge_gap=mm(0.001), refine=True)
refused_clean(env, "Region pick of a missing region", "CAD.BOOLEAN.COMMON", None,
              base="A", tool="Far", regions=["overlap"], name="RG")
refused_clean(env, "Region pick, unknown region name", "CAD.BOOLEAN.COMMON", "not one of",
              base="A", tool="Big", regions=["bogus"], name="RG")
env.doc.getObject("A").Shape  # operand still intact
check(len(env.doc.A.Shape.Solids) == 1 and close(env.doc.A.Shape.Volume, 1000.0, 1e-9),
      "the base operand is untouched after every refusal")

print("[4] shell: outputs validated, refusals leave the model usable")
env = Env("W1Shell")
env.box("Blk", 40, 30, 20)
blk = env.doc.Blk
top = next(i for i, f in enumerate(blk.Shape.Faces, 1) if abs(f.normalAt(0, 0).z - 1) < 1e-9)
side = next(i for i, f in enumerate(blk.Shape.Faces, 1) if abs(f.normalAt(0, 0).x + 1) < 1e-9)
out = committed_valid(env, "open-top shell with a thick side wall", "CAD.SHELL", solids=1, base="Blk", faces=[top],
                      thickness=mm(2), face_thickness=[{"face": side, "thickness": mm(6)}], name="S1")
if out is not None:
    check(out.Shape.Volume < blk.Shape.Volume and out.Shape.Volume > 0.0, "shell removed material and kept a wall")
refused_clean(env, "walls that fill the solid", "CAD.SHELL", "fill the whole", base="Blk", faces=[top],
              thickness=mm(2), face_thickness=[{"face": 1, "thickness": mm(45)}], name="S2")
refused_clean(env, "zero thickness", "CAD.SHELL", None, base="Blk", faces=[top], thickness=mm(0), name="S3")
refused_clean(env, "thickness beyond the body (closed)", "CAD.SHELL", None, base="Blk", thickness=mm(500), name="S4")
refused_clean(env, "a face that does not exist", "CAD.SHELL", None, base="Blk", faces=[99], thickness=mm(2), name="S5")
from foamcad.cad import shell_ext  # noqa: E402
try:
    shell_ext.build(Part.makeBox(10, 10, 10), {1}, 6.0, {})
    check(False, "per-face shell with 6 mm walls on a 10 mm box is refused")
except shell_ext.PerFaceShellError as exc:
    check(True, f"per-face shell with walls that meet is refused: {exc}")
sheet = Part.makePlane(10, 10)
try:
    shell_ext.plan(sheet, set(), 1.0, {})
    check(False, "a per-face shell of a bare face is refused")
except shell_ext.PerFaceShellError as exc:
    check("one solid" in str(exc), f"a per-face shell of a bare face is refused: {exc}")

print("[5] thicken: refusals are typed, valid results are valid solids")
env = Env("W1Thicken")
env.doc.addObject("Part::Feature", "Src").Shape = Part.makePlane(20, 20)
env.doc.recompute()
good = committed_valid(env, "a 2 mm thicken of a plane", "CAD.SURFACE.THICKEN", solids=1, name="Th", source=["Src.Face1"],
                       thickness=mm(2), side="normal")
if good is not None:
    check(close(good.Shape.Volume, 800.0, 1e-4), f"the thickened plane has the prism volume (V {good.Shape.Volume:g})")
refused_clean(env, "zero thickness", "CAD.SURFACE.THICKEN", None, name="Th0", source=["Src.Face1"], thickness=mm(0), side="normal")
refused_clean(env, "a source face that does not exist", "CAD.SURFACE.THICKEN", None, name="Th9", source=["Src.Face9"],
              thickness=mm(1), side="normal")
refused_clean(env, "a missing source object", "CAD.SURFACE.THICKEN", None, name="Th8", source=["Nope.Face1"],
              thickness=mm(1), side="normal")
refused_clean(env, "a negative thickness", "CAD.SURFACE.THICKEN", None, name="Th7", source=["Src.Face1"],
              thickness=mm(-1), side="normal")

print("[6] offscreen render guard (Gui/capture.py; pure) and the live save paths")
spec = importlib.util.spec_from_file_location("Gui.w1_capture", HERE / "Gui" / "capture.py")
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)
for value, transparent, want in (("", False, "FramebufferObject"), ("GrabFramebuffer", False, "GrabFramebuffer"),
                                 ("FramebufferObject", False, "FramebufferObject"), ("Coin3D", False, "FramebufferObject"),
                                 ("GrabFramebuffer", True, "FramebufferObject"), ("", True, "FramebufferObject")):
    check(capture.safe_save_picture(value, transparent) == want, f"safe_save_picture({value!r}, {transparent}) -> {want}")
for width, height in ((0, 0), (15, 400), (20000, 100), (11000, 11000)):
    try:
        capture.validate_size(width, height)
        check(False, f"{width} x {height} is refused")
    except ValueError:
        check(True, f"{width} x {height} is refused before any render")
try:
    capture.check_format("a.jpg", "Transparent")
    check(False, "a transparent JPEG is refused")
except ValueError:
    check(True, "a transparent JPEG is refused")
source = (HERE / "Gui" / "agent_session.py").read_text(encoding="utf-8")
if "ensure_safe_save_picture" in source:
    check(True, "agent_session guards its saveImage calls")
else:
    print("  [GAP] Gui/agent_session.py calls view.saveImage (MCP capture, window grab) without "
          "commands_views.ensure_safe_save_picture(); a user who changed View/SavePicture to the default "
          "renderer gets the BUG-347/365 rubber-band fault after an MCP capture (BUG-1471, request to lead)")

finish("W1 OUTPUT VALIDATION CHECK")
