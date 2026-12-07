# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-6 (BUG-1670): a headless-authored assembly (file saved WITHOUT GUI data) works in the real GUI.

An assembly of three boxes with a grounded Fixed and a Revolute joint is authored through the facade, saved, and
its GuiDocument.xml / GuiDocument data are removed from the .FCStd (exactly what a file written by FoamCADCmd
lacks). The file is opened in the live GUI; then CAD.ASSEMBLY.SOLVE and CAD.ASSEMBLY.DRAG run through the facade and
the joints' view providers are read back. Route: "headless-style file, real GUI open, facade ops, document read-back".
Run: bash Plan/artifacts/plan015-W4-20261024/run.sh H-6 gui Test/w4_h6_headless_joint_gui_check.py h6_joint
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import tempfile
import zipfile
from pathlib import Path

import FoamApp
import FoamGui

import w4_n9_22_lib as L
from w4_n9_22_lib import Invalid, close, mm, record, run_step, wait

L.OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h6_headless_joint_gui_check"))
ROUTE = "headless-style file (GUI data stripped) opened in the real GUI; facade ops; document read-back"


def ok(r):
    return r is not None and r.succeeded


def main():
    folder = Path(tempfile.mkdtemp(prefix="h6joint_"))
    doc = L.new_doc("H6Auth")
    boxes = []
    for i, x in enumerate((0, 40, 80)):
        b = doc.addObject("Part::Box", "Box%d" % i)
        b.Placement.Base = FoamApp.Vector(x, 0, 0)
        boxes.append(b)
    doc.recompute()
    asm = _settled(L.invoke("CAD.ASSEMBLY.CREATE", name="Assembly")).created[0].identifier
    links = [_settled(L.invoke("CAD.ASSEMBLY.INSERT", assembly=asm, source=b.Name)).created[0].identifier for b in boxes]
    _settled(L.invoke("CAD.ASSEMBLY.GROUND", assembly=asm, target=links[0]))
    j1 = _settled(L.invoke("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed", reference1=links[0] + ".Face1",
                  reference2=links[1] + ".Face1"))
    if not ok(j1):
        raise Invalid("authoring failed: %s" % j1.message)
    full = folder / "authored.FCStd"
    doc.saveAs(str(full))
    FoamApp.closeDocument(doc.Name)
    wait(300)
    bare = folder / "headless.FCStd"
    with zipfile.ZipFile(full) as zin, zipfile.ZipFile(bare, "w", zipfile.ZIP_DEFLATED) as zout:
        dropped = []
        for item in zin.infolist():
            if item.filename.lower().startswith("guidocument") or item.filename.lower().endswith(".iv"):
                dropped.append(item.filename)
                continue
            zout.writestr(item, zin.read(item.filename))
    record("J0 headless-style file built", "file surgery on a facade-authored save", "GuiDocument.xml removed",
           "GuiDocument.xml" in dropped, "dropped %s" % dropped)

    again = FoamApp.openDocument(str(bare))
    FoamApp.setActiveDocument(again.Name)
    # Capture before processing deferred post-open callbacks. No facade assembly
    # operation may repair the views before the ordinary-open oracle runs.
    def model_state(document):
        return [(o.Name, str(o.Placement),
                 repr(getattr(o, "Reference1", None)), repr(getattr(o, "Reference2", None)),
                 getattr(getattr(o, "ObjectToGround", None), "Name", None))
                for o in document.Objects if hasattr(o, "Placement")]
    before_model, before_undo = model_state(again), again.UndoCount
    wait(800)
    joints = [o for o in again.Objects if hasattr(o, "JointType")]
    import JointObject
    from foamcad.cad.assembly_operations import _joint_view_ready
    views = []
    for j in joints:
        vo = getattr(j, "ViewObject", None)
        provider = getattr(vo, "Proxy", None)
        ready = (isinstance(provider, JointObject.ViewProviderJoint)
                 and _joint_view_ready(provider, "Joint")
                 and provider.app_obj is j and vo.DisplayMode == "Wireframe")
        views.append((j.Name, type(provider).__name__, ready))
    grounds = [o for o in again.Objects if type(getattr(o, "Proxy", None)).__name__ == "GroundedJoint"]
    grounds_ready = bool(grounds) and all(
        isinstance(o.ViewObject.Proxy, JointObject.ViewProviderGroundedJoint)
        and _joint_view_ready(o.ViewObject.Proxy, "GroundedJoint")
        and o.ViewObject.Proxy.app_obj is o for o in grounds)
    record("J1 ordinary open initializes joint GUI state", ROUTE,
           "joint and grounded providers attached; model/references and Undo unchanged",
           bool(joints) and all(v[2] for v in views) and grounds_ready
           and model_state(again) == before_model and again.UndoCount == before_undo,
           "views %s grounded-ready %s model-unchanged %s undo %s -> %s" %
           (views, grounds_ready, model_state(again) == before_model, before_undo, again.UndoCount))
    from Gui.commands import session
    session(again)
    asm_obj = next(o for o in again.Objects if o.TypeId == "Assembly::AssemblyObject")
    mover = [o for o in again.Objects if o.TypeId == "App::Link"][-1]

    def solve():
        r = _settled(L.invoke("CAD.ASSEMBLY.SOLVE", assembly=asm_obj.Name))
        record("J2 CAD.ASSEMBLY.SOLVE", ROUTE, "succeeds", ok(r), "message %r" % getattr(r, "message", ""))

    run_step("J2", solve)

    def drag():
        x0 = mover.Placement.Base.x
        u = again.UndoCount
        r = _settled(L.invoke("CAD.ASSEMBLY.DRAG", assembly=asm_obj.Name, target=mover.Name,
                     translation=[mm(5), mm(0), mm(0)], commit=True, collision=False))
        dx = mover.Placement.Base.x - x0
        record("J3 CAD.ASSEMBLY.DRAG of the free occurrence", ROUTE, "succeeds, moved 5 mm, one undo step",
               ok(r) and close(dx, 5.0) and again.UndoCount - u == 1,
               "message %r dx %.4f undo steps %d" % (getattr(r, "message", ""), dx, again.UndoCount - u))

    run_step("J3", drag)

    def native():
        code = int(asm_obj.solve())
        record("J4 native assembly solve", ROUTE, "returns 0", code == 0, "code %s" % code)

    run_step("J4", native)
    L.finish("w4_h6_headless_joint")


main()
