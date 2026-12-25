# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless check: exploded views and configurations follow the model (F-7-3, F-7-5, F-7-6, F-7-7, F-7-10, F-7-12).

Run with FoamCADCmd. Prints [PASS]/[FAIL] per row; rows marked "control" are right without the PLAN-038 cure.
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from p38_world import World, at, check, close_all, is_main, mm, rounded, run, watchdog  # noqa: E402

from foamcad.cad import assembly_configs, assembly_tools  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402


def fresh():
    """Control: an assembly made with A 40 high"""
    w = World().two(height=40)
    w.explode()
    w.apply("ex")
    check("control: exploded", w.z(), 140.0)
    w.apply()
    check("control: assembled", w.z(), 40.0)


def apply_after_edit():
    """F-7-3: a view applied after an edit starts from the solved places"""
    w = World().two()
    w.explode()
    w.edit("A", Height=40)
    check("control: assembled follows the edit", w.z(), 40.0)
    w.apply("ex")
    check("exploded after the edit", w.z(), 140.0)
    w.apply()
    check("control: assembled again", w.z(), 40.0)
    w = w.reopen()
    w.apply("ex")
    check("exploded after save and reopen", w.z(), 140.0)
    close_all()

    w = World().two(joined=False, place=(5, 0, 0))
    w.explode()
    w.do("CAD.ASSEMBLY.PLACE", target="LA", position=at(-30, 0, 0))
    w.do("CAD.ASSEMBLY.PLACE", target="LB", position=at(60, 0, 0), rotation=Quantity(90.0, "deg"), axis="X")
    w.apply("ex")
    check("a part that is not in the view stays", w.place("LA"), (-30.0, 0.0, 0.0))
    check("a part placed later starts from there", w.place(), (60.0, 0.0, 100.0))
    check("a part turned later keeps its turn", round(w.doc.LB.Placement.Rotation.Angle, 3), 1.571)
    close_all()

    w = World().two(joined=False, place=(50, 0, 0))
    w.do("CAD.ASSEMBLY.GROUND", assembly=w.asm, target="LA")
    w.explode()
    w.do("CAD.ASSEMBLY.JOINT.CREATE", assembly=w.asm, name="J", joint_type="Fixed", reference1="LA.Face6",
         reference2="LB.Face5")
    w.apply("ex")
    check("a view made before the joint", w.place(), (0.0, 0.0, 110.0))


def edit_while_exploded():
    """F-7-7: an edit while exploded reaches the shown and the assembled places"""
    w = World().two()
    w.explode(apply=True)
    check("control: exploded", w.z(), 110.0)
    w.edit("A", Height=40)
    check("still exploded, after the edit", w.z(), 140.0)
    w.apply()
    check("assembled again", w.z(), 40.0)
    check("no clash after that", w.payload("CAD.ASSEMBLY.INTERFERENCE", assembly=w.asm).get("interference_count"), 0)
    close_all()

    w = World().two()
    w.explode(apply=True)
    w.edit("A", Height=40)
    w.doc.undo()
    w.doc.recompute()
    check("control: edit undone, exploded", w.z(), 110.0)
    w.apply()
    check("control: edit undone, assembled", w.z(), 10.0)
    close_all()

    w = World().two()
    w.explode(apply=True)
    w.do("CAD.FEATURE.SET", object="A", property="Height", value=mm(40))
    w = w.reopen()
    w.apply()
    check("edited, saved and reopened while exploded, then assembled", w.z(), 40.0)
    close_all()

    w = World().two(joined=False, place=(3, 2, 50))
    w.do("CAD.ASSEMBLY.GROUND", assembly=w.asm, target="LA")
    w.do("CAD.ASSEMBLY.JOINT.CREATE", assembly=w.asm, name="P", joint_type="Distance", reference1="LA.Face6",
         reference2="LB.Face5")
    x, y, z = w.place()
    w.explode(offset=(30, 0, 100), apply=True)
    w.edit("A", Height=40)
    w.apply()
    check("a part free to slide keeps its place in the free directions", w.place(), (x, y, z + 30.0))


def preview_and_lines():
    """F-7-6: preview and explode lines add the offset once"""
    def lines():
        return [[rounded(v.Point)[2] for v in o.Shape.Vertexes] for o in w.doc.Objects
                if o.Name.startswith("ExplodeLine_")]

    w = World().two()
    w.explode()
    for progress, z in ((0.5, 60.0), (1.0, 110.0)):
        places, _steps = assembly_tools.step_placements(w.doc.getObject(w.asm), "ex", progress)
        check("preview at %g" % progress, round(places["LB"][2], 3), z)
    w.do("CAD.ASSEMBLY.EXPLODE.LINES", assembly=w.asm, name="ex")
    check("line drawn while assembled", lines(), [[15.0, 115.0]])
    w.apply("ex")
    w.do("CAD.ASSEMBLY.EXPLODE.LINES", assembly=w.asm, name="ex")
    check("control: line drawn while exploded", lines(), [[15.0, 115.0]])


def _scene():
    w = World().two()
    w.box("Q")
    w.insert("Q", "LC", (60, 0, 20))
    return w


def _with_refs():
    w = _scene()
    w.do("CAD.ASSEMBLY.MATEREF.SET", part="A", element="Face6", name="seat")
    w.do("CAD.ASSEMBLY.MATEREF.SET", part="Q", element="Face5", name="seat")
    return w


def _with_slider():
    w = _scene()
    w.do("CAD.ASSEMBLY.JOINT.REMOVE", assembly=w.asm, joint="J")
    w.do("CAD.ASSEMBLY.JOINT.CREATE", assembly=w.asm, name="JS", joint_type="Slider", reference1="LA.Face6",
         reference2="LB.Face5")
    return w


def _with_sub():
    w = _scene()
    sub = w.new_assembly("Sub")
    w.insert("Q", "SQ", assembly=sub)
    w.insert("B", "SB", (0, 30, 0), assembly=sub)
    w.insert(sub, "LS", (0, 100, 0))
    return w


OPERATIONS = (
    ("Pattern", _scene, "CAD.ASSEMBLY.PATTERN",
     dict(targets=["LC"], kind="linear", count=2, direction="X", spacing=mm(40))),
    ("Duplicate", _scene, "CAD.ASSEMBLY.DUPLICATE", dict(targets=["LC"])),
    ("Drag", _scene, "CAD.ASSEMBLY.DRAG", dict(target="LC", translation=at(5, 0, 0), commit=True)),
    ("Mate", _scene, "CAD.ASSEMBLY.MATE.CREATE",
     dict(mate_type="Coincident", reference1="LA.Face2", reference2="LC.Face1")),
    ("Mate reference", _with_refs, "CAD.ASSEMBLY.MATEREF.APPLY", dict(target="LC", others=["LA"])),
    ("Motion", _with_slider, "CAD.ASSEMBLY.MOTION.CREATE",
     dict(joint="JS", motion_type="Linear", formula="10*time", run=True, frame=5)),
    ("Flexible", _with_sub, "CAD.ASSEMBLY.FLEXIBLE", dict(target="LS", flexible=True)),
    ("Mirror of a component", _scene, "CAD.MIRROR", dict(base="LC", plane="XY")),
    ("Move of a component", _scene, "DIRECT.MOVE.COMPONENT", dict(target="LC", position=at(70, 0, 20))),
    ("control: Replace", _scene, "CAD.ASSEMBLY.REPLACE", dict(target="LC", source="B")),
    ("control: Delete", _scene, "CAD.ASSEMBLY.DELETE.OCCURRENCE", dict(target="LB")),
)


def operations_while_exploded():
    """F-7-5: an operation done while exploded gives the same assembled places as done while assembled"""
    def result(scene, operation, params, exploded):
        w = scene()
        if exploded:
            w.explode(what=["LB", "LC"] + (["LS"] if w.doc.getObject("LS") else []), apply=True)
        if operation.startswith("CAD.ASSEMBLY."):
            params = dict(params, assembly=w.asm)
        done = w.do(operation, **params).succeeded
        asm = w.doc.getObject(w.asm)
        if assembly_configs.exploded_target(asm) is not None:
            w.apply()
        places = {o.Name: rounded(o.Placement.Base) for o in assembly_configs.movable(asm)}
        close_all()
        return done, places

    for label, scene, operation, params in OPERATIONS:
        done, truth = result(scene, operation, params, False)
        if not check("control: %s works while assembled" % label.replace("control: ", ""), done, True):
            continue
        check("%s while exploded" % label, result(scene, operation, params, True), (True, truth))


def suppressed_stays_off():
    """F-7-10: applying a configuration does not bring a suppressed part back"""
    w = World().two()
    joint = next(o for o in w.doc.Objects if o.Label == "J" or o.Name == "J")
    w.do("CAD.ASSEMBLY.CONFIG.SAVE", assembly=w.asm, name="all")
    w.do("CAD.ASSEMBLY.CONFIG.SAVE", assembly=w.asm, name="joints", states=["joints"])
    w.suppress("LB")
    check("control: hidden and its joint off", (w.doc.LB.Visibility, joint.Suppressed), (False, True))
    w.apply("all")
    check("still hidden after a configuration", w.doc.LB.Visibility, False)
    w.apply("joints")
    check("its joint still off after a configuration with joints", joint.Suppressed, True)
    w.doc.LB.Visibility = False
    w.explode("view", ("LA",))
    w.suppress("LB", False)
    w.apply("view")
    check("a view saved while it was suppressed does not hide it later", w.doc.LB.Visibility, True)


def saved_positions():
    """Decided: a configuration saved with positions stays as saved"""
    w = World().two()
    w.do("CAD.ASSEMBLY.CONFIG.SAVE", assembly=w.asm, name="places", placements=True)
    w.edit("A", Height=40)
    w.apply("places")
    check("control: saved position", w.z(), 10.0)
    w.apply()
    check("control: assembled again", w.z(), 40.0)


def line_folders():
    """F-7-12: explode lines: one folder for each view of each assembly"""
    def folders():
        return [len(o.Group) for o in w.doc.Objects
                if o.TypeId == "App::DocumentObjectGroup" and o.Name.startswith("ExplodeLines")]

    def draw(**params):
        w.do("CAD.ASSEMBLY.EXPLODE.LINES", assembly=w.asm, **params)

    w = World().two(joined=False, place=(20, 0, 0))
    w.explode("plain")
    draw(name="plain")
    draw(name="plain")
    check("control: name without a space, drawn twice", folders(), [1])
    draw(name="plain", clear=True)
    w.explode("My view")
    draw(name="My view")
    draw(name="My view")
    check("name with a space, drawn twice", folders(), [1])
    draw(name="My view", clear=True)
    check("lines cleared", folders(), [])
    draw(name="My view")
    w.do("CAD.ASSEMBLY.CONFIG.DELETE", assembly=w.asm, name="My view")
    check("view deleted: its lines are gone", [o.Name for o in w.doc.Objects if o.Name.startswith("ExplodeLine_")], [])
    close_all()

    w = World().two(joined=False, place=(20, 0, 0))
    w.explode("v")
    draw(name="v")
    w.asm = w.new_assembly("Other")
    w.insert("B", "LX")
    w.explode("v", ("LX",))
    draw(name="v")
    check("the same view name in two assemblies",
          sorted(o.Name for o in w.doc.Objects if o.Name.startswith("ExplodeLine_")), ["ExplodeLine_LB", "ExplodeLine_LX"])


if is_main(__name__, globals().get("__spec__")):
    watchdog()
    raise SystemExit(run(fresh, apply_after_edit, edit_while_exploded, preview_and_lines, operations_while_exploded,
                         suppressed_stays_off, saved_positions, line_folders))
