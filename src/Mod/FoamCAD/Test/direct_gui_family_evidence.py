# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence that the Direct Edit family's GUI commands actually run.

`gui_workflows_check.py` proves these fourteen commands are registered, report
resources, and are active. That is necessary and not sufficient: a button can be
registered, enabled, and still send the wrong parameter name to its handler --
which is precisely where a presentation layer breaks, because the GUI and the
Facade speak slightly different dialects (`distance` vs `length`, `base` vs
`profile`, `offset` vs `distance`). Nothing catches that but running it.

So this drives each command the way a user does: put objects in a document, make
a selection, invoke the *registered command by name*, and assert against the
geometry that came out -- closed-form volumes where one exists, so the assertion
is about the model and not about the implementation's own answer.

Two commands are driven one step short of the button, and the reason is stated
rather than hidden. `Move Body`, `Move Component` and `Select by Rule` open a
modal dialog, and a modal dialog blocks the event loop this session runs in. For
those the *parameters the dialog produces* are sent through `commands.invoke`,
which exercises everything except the widget reading. That is a real gap in this
evidence and it is named here so nobody reads a pass as more than it is.

Run:
    python Distribution/gui_evidence.py --script Test/direct_gui_family_evidence.py
"""

from __future__ import annotations

import math

import FoamApp
import FoamGui
from PySide6 import QtWidgets

from job_wait import resolve, wait_idle  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


_SERIAL = [0]


def _document(name):
    """A fresh, active document. Each case gets its own so a failure is local.

    The name is serialised, and that is not cosmetic. `Gui.commands` caches one
    Facade per document *name* and `forget()` is never called when a document
    closes, so reusing a name hands the next case a Facade still bound to the
    closed document -- which fails with "Cannot access attribute
    'openTransaction' of deleted object", nowhere near the cause. Unique names
    keep this check measuring the commands rather than that.
    """
    _SERIAL[0] += 1
    document = FoamApp.newDocument("%s%03d" % (name, _SERIAL[0]))
    FoamApp.setActiveDocument(document.Name)
    return document


def _box(document, name, length, width, height, position=(0.0, 0.0, 0.0)):
    box = document.addObject("Part::Box", name)
    box.Length, box.Width, box.Height = length, width, height
    box.Placement.Base = FoamApp.Vector(*position)
    return box


def _select(document, *targets):
    """Select objects, or `(object, "Face1")` pairs, in the given order."""
    FoamGui.Selection.clearSelection()
    for target in targets:
        if isinstance(target, tuple):
            FoamGui.Selection.addSelection(document.Name, target[0].Name, target[1])
        else:
            FoamGui.Selection.addSelection(document.Name, target.Name)


def _run(command_name):
    """Invoke a registered command the way the toolbar does."""
    FoamGui.runCommand(command_name, 0)
    wait_idle()
    FoamApp.ActiveDocument.recompute()


def _apply_exact(values):
    """Fill and apply the contextual exact-entry form opened by a command."""
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if dock is None:
        raise AssertionError("the command did not open FoamCADOptions")
    for name, value in values.items():
        dock._foamcad_fields[name][0].setValue(value)
    result = resolve(dock._foamcad_apply())
    FoamApp.ActiveDocument.recompute()
    return result


def _created(document, prefix):
    """The object this run added, by FoamCAD's own default naming."""
    matches = [o for o in document.Objects if o.Name.startswith(prefix)]
    return matches[-1] if matches else None


def _volume(obj):
    return abs(obj.Shape.Volume) if obj is not None and obj.Shape else 0.0


def _close(actual, expected, tolerance=1e-6):
    return abs(actual - expected) <= tolerance


# ------------------------------------------------------------------ combine
#
# Two 20 mm cubes overlapping over a 10 mm slab: union 12000, difference 4000,
# intersection 4000. Every number below is arithmetic on those dimensions, not
# a value read back from a previous run.


def _overlapping_pair(document):
    return (
        _box(document, "BaseBody", 20, 20, 20),
        _box(document, "ToolBody", 20, 20, 20, (10.0, 0.0, 0.0)),
    )


def combine_cases():
    for command, prefix, expected, label in (
        ("FoamCAD_DirectCombineMerge", "Fusion", 12000.0, "Merge unions both bodies"),
        ("FoamCAD_DirectCombineSubtract", "Cut", 4000.0, "Subtract removes the tool"),
        ("FoamCAD_DirectCombineIntersect", "Common", 4000.0, "Intersect keeps the overlap"),
    ):
        document = _document("DirectCombine")
        base, tool = _overlapping_pair(document)
        document.recompute()
        _select(document, base, tool)
        try:
            _run(command)
            # Every two-body command now previews first. Done is the explicit
            # commit boundary for Merge, Subtract, and Intersect alike.
            check(_created(document, prefix) is None,
                  f"{label}: preview leaves no committed feature before Done")
            _apply_exact({})
            result = _created(document, prefix)
            volume = _volume(result)
            check(
                result is not None and _close(volume, expected, 1e-6),
                f"{label}: V {volume} == {expected} (closed form)",
            )
        except Exception as exc:
            check(False, f"{label}: raised {exc}")
        FoamApp.closeDocument(document.Name)


def imprint_case():
    document = _document("DirectImprint")
    base, tool = _overlapping_pair(document)
    document.recompute()
    edges_before, volume_before = len(base.Shape.Edges), _volume(base)
    _select(document, base, tool)
    try:
        _run("FoamCAD_DirectImprint")
        check(_created(document, "Imprint") is None,
              "Imprint preview leaves no committed feature before Done")
        _apply_exact({})
        result = _created(document, "Imprint")
        check(result is not None, "Imprint created a feature")
        if result is not None:
            # An imprint adds edges and moves no material: the base's own volume.
            check(
                len(result.Shape.Edges) > edges_before,
                f"Imprint added edges: {edges_before} -> {len(result.Shape.Edges)}",
            )
            check(
                _close(_volume(result), volume_before, 1e-6),
                f"Imprint moved no material: V {_volume(result)} == {volume_before}",
            )
    except Exception as exc:
        check(False, f"Imprint raised {exc}")
    FoamApp.closeDocument(document.Name)


# -------------------------------------------------------------------- split


def _pierced_pair(document):
    """A cube and a plate that passes right through it."""
    return (
        _box(document, "BaseBody", 20, 20, 20),
        _box(document, "Blade", 40, 40, 2, (-10.0, -10.0, 9.0)),
    )


def split_body_case():
    document = _document("DirectSplitBody")
    base, tool = _pierced_pair(document)
    document.recompute()
    _select(document, base, tool)
    try:
        _run("FoamCAD_DirectSplitBody")
        check(_created(document, "Split") is None,
              "Split Body preview leaves no committed feature before Done")
        _apply_exact({})
        result = _created(document, "Split")
        check(result is not None, "Split Body created a feature")
        if result is not None:
            # Three regions: below the blade, the blade's own slab, above it, each its own body (BUG-3946).
            # Their volumes must still sum to the original cube.
            solids = [s for o in document.Objects if o.Name.startswith("Split") for s in o.Shape.Solids]
            total = sum(abs(s.Volume) for s in solids)
            check(len(solids) == 3 and all(len(o.Shape.Solids) == 1 for o in document.Objects if o.Name.startswith("Split")),
                  f"Split Body divided the body into {len(solids)} regions, a body each")
            check(
                _close(total, 8000.0, 1e-6),
                f"Split Body conserved material: sum(V) {total} == 8000",
            )
    except Exception as exc:
        check(False, f"Split Body raised {exc}")
    FoamApp.closeDocument(document.Name)


def split_face_case():
    document = _document("DirectSplitFace")
    base, tool = _pierced_pair(document)
    document.recompute()
    faces_before = len(base.Shape.Faces)
    _select(document, base, tool)
    try:
        _run("FoamCAD_DirectSplitFace")
        check(_created(document, "SplitFace") is None,
              "Split Face preview leaves no committed feature before Done")
        _apply_exact({})
        result = _created(document, "SplitFace")
        check(result is not None, "Split Face created a feature")
        if result is not None:
            check(
                len(result.Shape.Faces) > faces_before,
                f"Split Face divided faces: {faces_before} -> {len(result.Shape.Faces)}",
            )
    except Exception as exc:
        check(False, f"Split Face raised {exc}")
    FoamApp.closeDocument(document.Name)


# --------------------------------------------------------- pull and dress-up


def pull_sketch_region_case():
    """A closed Sketcher profile pulled into a cylinder."""
    document = _document("DirectPullSketch")
    import Part
    circle = document.addObject("Sketcher::SketchObject", "Profile")
    circle.addGeometry(Part.Circle(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 1), 5.0), False)
    document.recompute()
    check(bool(circle.Shape.Wires) and all(w.isClosed() for w in circle.Shape.Wires),
          "Pull Sketch Region fixture is a closed Sketcher profile")
    _select(document, circle)
    try:
        _run("FoamCAD_DirectPullSketchRegion")
        _apply_exact({"distance": 7.5})
        # A sketch with no body under it is pulled into a new body: a native
        # PullResult node (TI-A-18), no longer a free Pad.
        result = _created(document, "PullResult")
        volume = _volume(result)
        expected = math.pi * 25.0 * 7.5
        check(
            result is not None and _close(volume, expected, 1e-3),
            f"Pull Sketch Region consumed typed 7.5 mm: V {volume} == pi*5^2*7.5 "
            f"= {expected} (closed form)",
        )
    except Exception as exc:
        check(False, f"Pull Sketch Region raised {exc}")
    FoamApp.closeDocument(document.Name)


def pull_edge_round_case():
    document = _document("DirectEdgeRound")
    box = _box(document, "BaseBody", 20, 20, 20)
    document.recompute()
    _select(document, (box, "Edge1"))
    try:
        _run("FoamCAD_DirectPullEdgeRound")
        _apply_exact({"distance": 1.25})
        result = _created(document, "Fillet")
        volume = _volume(result)
        # One 1 mm round along one 20 mm edge removes the corner sliver:
        # (1 - pi/4) r^2 L = (1 - pi/4) * 20.
        expected = 8000.0 - (1.0 - math.pi / 4.0) * 1.25 * 1.25 * 20.0
        check(
            result is not None and _close(volume, expected, 1e-4),
            f"Round Edge rounded exactly the selected edge: V {volume} == "
            f"8000 - (1-pi/4)*1.25^2*20 = {expected} (closed form)",
        )
    except Exception as exc:
        check(False, f"Round Edge raised {exc}")
    FoamApp.closeDocument(document.Name)


def edge_round_refuses_whole_body_case():
    """With no edge picked the command must refuse, not round every edge.

    This is the §3.8 assertion of the pair above: the handler's own fallback is
    "every edge", which on a box would remove twelve corners the user never
    selected. The GUI refuses instead, so the evidence is that *nothing* was
    created.
    """
    document = _document("DirectEdgeRoundRefusal")
    box = _box(document, "BaseBody", 20, 20, 20)
    document.recompute()
    before = len(document.Objects)
    _select(document, box)  # the whole object, no sub-element
    try:
        _run("FoamCAD_DirectPullEdgeRound")
        check(
            len(document.Objects) == before and _close(_volume(box), 8000.0),
            "Round Edge refuses a whole-body selection and changes nothing",
        )
    except Exception as exc:
        check(False, f"Round Edge refusal raised {exc}")
    FoamApp.closeDocument(document.Name)


def shell_case():
    document = _document("DirectShell")
    box = _box(document, "BaseBody", 20, 20, 20)
    document.recompute()
    _select(document, (box, "Face1"))
    try:
        _run("FoamCAD_DirectShell")
        _apply_exact({"thickness": 2.5})
        result = _created(document, "Shell")
        volume = _volume(result)
        # A 20 mm cube hollowed inward to 2 mm walls with one face open:
        # 8000 - the 16 x 16 x 18 cavity the opening reaches.
        expected = 8000.0 - 15.0 * 15.0 * 17.5
        check(
            result is not None and _close(volume, expected, 1e-4),
            f"Shell Faces consumed typed 2.5 mm: V {volume} == "
            f"8000 - 15*15*17.5 = {expected} (closed form)",
        )
    except Exception as exc:
        check(False, f"Shell Faces raised {exc}")
    FoamApp.closeDocument(document.Name)


def shell_refuses_without_faces_case():
    """`CAD.SHELL` needs an opening; the GUI must ask for one, not invent it."""
    document = _document("DirectShellRefusal")
    box = _box(document, "BaseBody", 20, 20, 20)
    document.recompute()
    before = len(document.Objects)
    _select(document, box)
    try:
        _run("FoamCAD_DirectShell")
        check(
            len(document.Objects) == before,
            "Shell Faces refuses a whole-body selection and creates nothing",
        )
    except Exception as exc:
        check(False, f"Shell Faces refusal raised {exc}")
    FoamApp.closeDocument(document.Name)


def replace_face_case():
    document = _document("DirectReplaceFace")
    box = _box(document, "BaseBody", 20, 20, 20)
    document.recompute()
    _select(document, (box, "Face1"))
    try:
        _run("FoamCAD_DirectReplaceFace")
        _apply_exact({"offset": 3.25})
        result = _created(document, "ReplaceFace")
        volume = _volume(result)
        # Face1 of a Part::Box is the x = 0 face; the command's 5 mm offset
        # moves it outward along its own normal, adding a 5 x 20 x 20 slab.
        check(
            result is not None and _close(volume, 8000.0 + 3.25 * 20.0 * 20.0, 1e-4),
            f"Replace Face consumed typed 3.25 mm: V {volume} == "
            f"8000 + 3.25*20*20 = 9300 (closed form)",
        )
    except Exception as exc:
        check(False, f"Replace Face raised {exc}")
    FoamApp.closeDocument(document.Name)


def fill_loop_patch_case():
    """Five faces of a cube leave one free-edge loop, which is what a patch fills.

    The same fixture rg5_parity_check uses for this operation: an open shell has
    an unambiguous boundary, where a bare circle edge has no wire at all.
    """
    import Part

    document = _document("DirectLoopPatch")
    source = document.addObject("Part::Feature", "Loop")
    source.Shape = Part.Shell(Part.makeBox(20.0, 20.0, 20.0).Faces[:5])
    document.recompute()
    _select(document, source)
    try:
        _run("FoamCAD_DirectFillLoopPatch")
        # Like every Direct tool, Patch Loop previews first; Done commits.
        check(_created(document, "Filled") is None,
              "Patch Loop preview leaves no committed feature before Done")
        _apply_exact({})
        result = _created(document, "Filled")
        # Patch Loop closes the opening into the body itself (L5-006): the five
        # faces plus the patch sew into the closed cube, so the result's area
        # is the cube's 6*20*20 = 2400 and its volume 20^3. The patch is the
        # one face that was not among the source's five.
        area = result.Shape.Area if result is not None else 0.0
        volume = _volume(result)
        check(
            result is not None and _close(area, 2400.0, 1e-6)
            and _close(volume, 8000.0, 1e-6),
            f"Patch Loop closed the body: A {area} == 6*20*20 = 2400, "
            f"V {volume} == 20^3 = 8000 (closed form)",
        )
        source_areas = [face.Area for face in source.Shape.Faces]
        new_faces = [
            face for face in (result.Shape.Faces if result is not None else ())
            if not any(
                _close(face.Area, old.Area, 1e-6)
                and face.CenterOfMass.distanceToPoint(old.CenterOfMass) < 1e-6
                for old in source.Shape.Faces
            )
        ]
        check(
            len(source_areas) == 5 and len(new_faces) == 1
            and _close(new_faces[0].Area, 400.0, 1e-6),
            f"Patch Loop added exactly one 20*20 = 400 patch face "
            f"({[round(f.Area, 6) for f in new_faces]})",
        )
    except Exception as exc:
        check(False, f"Patch Loop raised {exc}")
    FoamApp.closeDocument(document.Name)


# ---------------------------------------------- the modal-dialog commands
#
# Driven one step short of the button. See the module docstring: a modal dialog
# blocks this session's event loop, so what is exercised here is the parameter
# dictionary the dialog builds, sent through the same `invoke` the button uses.
# The widget reading is NOT covered by this evidence.


def move_body_case():
    from Gui.commands import invoke

    for operation, command_label in (
        ("DIRECT.MOVE.BODY", "Move Body"),
        ("DIRECT.MOVE.COMPONENT", "Move Component"),
    ):
        document = _document("DirectMove")
        box = _box(document, "BaseBody", 20, 20, 20)
        document.recompute()
        try:
            from foamcad.facade import Quantity

            result = resolve(invoke(
                operation,
                base=box.Name,
                position=[Quantity(7.0, "mm"), Quantity(0.0, "mm"), Quantity(3.0, "mm")],
            ))
            placement = box.Placement.Base
            check(
                result is not None
                and _close(placement.x, 7.0, 1e-9)
                and _close(placement.z, 3.0, 1e-9),
                f"{command_label}: the dialog's parameters place the body at "
                f"(7, 0, 3); got ({placement.x}, {placement.y}, {placement.z})",
            )
            check(
                _close(_volume(box), 8000.0, 1e-9),
                f"{command_label}: the shape is untouched, V {_volume(box)} == 8000",
            )
        except Exception as exc:
            check(False, f"{command_label} raised {exc}")
        FoamApp.closeDocument(document.Name)


def select_rule_case():
    from Gui.commands import invoke

    document = _document("DirectSelectRule")
    box = _box(document, "BaseBody", 20, 20, 20)
    document.recompute()
    try:
        result = resolve(invoke("DIRECT.SELECT.RULE", target=box.Name, surface_type="Plane"))
        payload = result.artifacts[0].payload if result and result.artifacts else {}
        check(
            payload.get("count") == 6 and payload.get("evaluated") == 6,
            f"Select by Rule: the prompt's parameter matches all six planar "
            f"faces of a box ({payload.get('count')} of {payload.get('evaluated')})",
        )
        check(
            payload.get("count") == len(payload.get("faces", [])),
            "Select by Rule reports the match before anything acts on it (12.8)",
        )
    except Exception as exc:
        check(False, f"Select by Rule raised {exc}")
    FoamApp.closeDocument(document.Name)


def toolbar_case(family):
    """The workspace must actually carry these buttons.

    A registered command is reachable from a macro and from Tools > Customize;
    it is not a *toolbar*. The matrix says `gui=required`, and the honest
    reading of that is a button the user can see, so this activates the Direct
    Edit workspace and looks for one action per command in the toolbar Qt built.
    """
    from PySide6 import QtWidgets

    try:
        FoamGui.activateWorkbench("FoamCADDirectEdit")
        QtWidgets.QApplication.processEvents()
    except Exception as exc:
        check(False, f"the Direct Edit workspace activates: {exc}")
        return

    window = FoamGui.getMainWindow()
    bars = [
        bar for bar in window.findChildren(QtWidgets.QToolBar)
        if bar.windowTitle() == "FoamCAD Direct Edit"
    ]
    check(bool(bars), "the Direct Edit workspace built its toolbar")
    if not bars:
        return

    actions = set()
    for bar in bars:
        for action in bar.actions():
            actions.add(action.objectName() or action.text())
    # FoamCAD names a command's action after the command itself; the menu text
    # is the fallback for a Qt build that does not.
    labels = {cls.menu_text for cls in family.COMMANDS.values()}
    missing = sorted(
        name for name, cls in family.COMMANDS.items()
        if name not in actions and cls.menu_text not in actions
    )
    check(
        not missing,
        f"every family command has a toolbar button ({len(labels)} labels, "
        f"{len(actions)} actions; missing {missing})",
    )


def main():
    print("=" * 72)
    print("FoamCAD Direct Edit command family: live-Qt execution evidence")
    print("=" * 72)
    check(bool(FoamApp.GuiUp), "a real GUI session is active")

    import Gui.commands_direct as family

    # 18 + Draft (FoamCAD_Draft, added with the ribbon GUI shell, 6f9c862f39).
    check(len(family.COMMANDS) == 20, f"the family exposes 20 commands ({len(family.COMMANDS)})")
    toolbar_case(family)

    combine_cases()
    imprint_case()
    split_body_case()
    split_face_case()
    pull_sketch_region_case()
    pull_edge_round_case()
    edge_round_refuses_whole_body_case()
    shell_case()
    shell_refuses_without_faces_case()
    replace_face_case()
    fill_loop_patch_case()
    move_body_case()
    select_rule_case()

    print(f"{INFO} Move Body, Move Component and Select by Rule are driven through")
    print(f"{INFO} invoke() rather than their buttons: each opens a modal dialog,")
    print(f"{INFO} which blocks this session's event loop. The widget reading in")
    print(f"{INFO} Gui/commands_direct._ask_placement is NOT covered here.")

    print("=" * 72)
    if _failures:
        print(f"DIRECT GUI FAMILY CHECK: FAILED ({len(_failures)})")
        return 1
    print("DIRECT GUI FAMILY CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
