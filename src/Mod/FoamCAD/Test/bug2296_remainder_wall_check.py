# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2296 native check (FoamCADCmd): a rule-based wall group ("every face of the body no other region claims")
follows a parametric edit without review; the same group as a plain face list still goes to review.  The rule
travels with the document: saved, closed and reopened into a new facade, the wall still follows the next edit.
Run:  FoamCADCmd Test/bug2296_remainder_wall_check.py
"""
import FoamApp
from _bugfix_env import (CapabilityRegistry, Env, Facade, check, finish, mm, register_cad,  # noqa: E402,I001
                         register_naming, register_param)


def scenario(label, rule):
    env = Env(f"bug2296_{label}")
    check(env.run("PARAM.REGISTER", name="Thickness", value=mm(4.0), minimum=mm(1.0)).succeeded, f"[{label}] register Thickness")
    # The body is a Boolean result, as a CFD fluid is: a bare primitive's faces are accepted on constructor lineage
    # alone (no geometry match), so a face-list wall would never go to review there and the control would prove nothing.
    check(env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(40), width=mm(30), height=mm(4)).succeeded,
          f"[{label}] box")
    check(env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Pin", radius=mm(3), height=mm(40)).succeeded,
          f"[{label}] pin")
    env.obj("Pin").Placement.Base = FoamApp.Vector(20, 15, -10)
    body = env.doc.addObject("Part::Cut", "Body")
    body.Base, body.Tool = env.obj("Block"), env.obj("Pin")
    env.doc.recompute()
    check(env.run("PARAM.BIND.PROPERTY", parameter="thickness", object="Block", property="Height").succeeded,
          f"[{label}] bind Height")
    shape = env.obj("Body").Shape
    # the inlet is a face the edit leaves alone (the bottom one), as an enclosure face is in a CFD fluid
    top = [f"Body.Face{i}" for i, f in enumerate(shape.Faces, 1) if abs(f.CenterOfMass.z) < 1e-6]
    rest = [f"Body.Face{i}" for i in range(1, len(shape.Faces) + 1) if f"Body.Face{i}" not in top]
    check(env.run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=top).succeeded, f"[{label}] inlet = bottom face")
    extra = {"remainder_of": ["Body"]} if rule else {}
    check(env.run("SEM.SURFACE.CREATE", name="Wall", role="wall", members=rest, **extra).succeeded, f"[{label}] wall")
    r = env.run("PARAM.SET", parameter="Thickness", value=mm(5.0), rebuild=True, quiet=not rule)
    if rule:
        check(r.succeeded, f"[{label}] thickness 4 -> 5: {r.message}")
    else:  # the edit lands but the revision is held for review (its blocking finding), which is what the control shows
        check("need review" in r.message, f"[{label}] thickness 4 -> 5 is held for review: {r.message}")
    wall = next(x for x in env.regions.regions.values() if x.display_name == "Wall")
    pending = wall.review_state.value == "pending_review"
    if rule:
        reopened(env)
    return pending


def reopened(env):
    """Save, close, reopen into a new facade (as a later session or a FoamScan study case does) and edit again."""
    import os
    import tempfile

    from foamcad.agent.persistence import load_from_document as load_workflow, save_to_document as save_workflow
    from foamcad.revision.persistence import load_from_document as load_regions

    save_workflow(env.facade)
    path = os.path.join(tempfile.mkdtemp(prefix="bug2296_"), "wall.FCStd")
    env.doc.saveAs(path)
    name = env.doc.Name
    FoamApp.closeDocument(name)
    doc = FoamApp.openDocument(path)
    try:
        graph, journal = load_workflow(doc)
        regions = load_regions(doc)
        wall = next(x for x in regions.regions.values() if x.display_name == "Wall")
        check(wall.remainder_of == ("Body",), f"[reopen] the wall keeps its rule (remainder_of {wall.remainder_of})")
        env.doc, env.graph, env.regions = doc, graph, regions
        env.facade = Facade(graph=graph, regions=regions, capabilities=CapabilityRegistry.from_csv(), journal=journal,
                            document=doc)
        register_cad(env.facade)
        register_param(env.facade)
        register_naming(env.facade)
        before = sum(1 for _ in env.obj("Body").Shape.Faces)
        r = env.run("PARAM.SET", parameter="Thickness", value=mm(6.0), rebuild=True)
        height = env.obj("Block").Height.Value
        check(r.succeeded and abs(height - 6.0) < 1e-9, f"[reopen] thickness 5 -> 6: {r.message} (Block.Height {height})")
        wall = next(x for x in env.regions.regions.values() if x.display_name == "Wall")
        faces = len(env.obj("Body").Shape.Faces)
        check(wall.review_state.value != "pending_review" and faces == before,
              f"[reopen] the wall follows without review ({wall.review_state.value}; {faces} faces)")
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    check(not scenario("rule", True), "the rule-based wall group needs no review (same face count)")
    check(scenario("list", False), "the plain face-list wall group still goes to review (control)")
    finish("BUG2296")


main()
