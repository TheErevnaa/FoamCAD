# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named Regions list edits, native check (FoamCADCmd; PLAN-021 lane 1FG for lane 3E, audit A6-02).

On a box: SEM.SURFACE.CREATE.BATCH makes one region per face (one revision); SEM.SURFACE.REMOVE_MEMBER,
SEM.REGION.SET_COLOR and SEM.REGION.DELETE each run once and DOC.HISTORY.UNDO takes each back in one step,
leaving the names exactly as before (ids, members in order, colours); a refusal of each changes nothing.
Run:  FoamCADCmd Test/region_edit_ops_check.py
"""
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

from foamcad.facade import history  # noqa: E402
from foamcad.prep.handlers import HANDLERS as PREP  # noqa: E402
from foamcad.revision.persistence import head_state  # noqa: E402


def main():
    env = Env("regionedit")
    for op in sorted(history.UNRECORDED):  # DOC.HISTORY.UNDO, as the session registers it
        env.facade.register(op, PREP[op])
    check(env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(40), width=mm(30), height=mm(20)).succeeded,
          "box")

    def state():
        return head_state(env.regions, env.graph.head)

    def ids(result, kind, key):
        return next(a.payload[key] for a in result.artifacts if a.kind == kind)

    def undone(label, result, before):
        check(result.succeeded, f"{label}: {result.message}")
        undo = env.run("DOC.HISTORY.UNDO")
        check(undo.succeeded and state() == before, f"{label}: one DOC.HISTORY.UNDO restores the names exactly "
                                                     f"({undo.message})")

    def refused(label, result, before, fragment):
        check(not result.succeeded and fragment in result.message and state() == before,
              f"{label} is refused and changes nothing: {result.message}")

    print("[1] SEM.SURFACE.CREATE.BATCH: one region per face")
    before, head = state(), env.graph.head
    entries = [{"name": f"Face {i}", "members": [f"Box.Face{i}"]} for i in range(1, 7)]
    r = env.run("SEM.SURFACE.CREATE.BATCH", regions=entries)
    check(r.succeeded and env.graph.get(env.graph.head).parent == head, f"six regions in one revision: {r.message}")
    created = ids(r, "semantic_regions_created", "created")
    check([str(s) for s in env.regions.regions] == created, f"created in input order: {created}")
    undo = env.run("DOC.HISTORY.UNDO")
    check(undo.succeeded and state() == before and not env.regions.regions, f"one undo removes all six: {undo.message}")
    refused("an entry claiming a face another entry claims",
            env.run("SEM.SURFACE.CREATE.BATCH", quiet=True, regions=entries + [{"name": "Twin", "members": ["Box.Face1"]}]),
            before, "entry 6")
    r = env.run("SEM.SURFACE.CREATE.BATCH", regions=[{"name": "Inlet", "members": ["Box.Face1", "Box.Face2"], "role": "inlet",
                                                      "description": "suggested from Box.Face1"},
                                                     {"name": "Wall", "members": [f"Box.Face{i}" for i in range(3, 7)]}])
    check(r.succeeded, f"Inlet + Wall: {r.message}")
    inlet, wall = ids(r, "semantic_regions_created", "created")
    descriptions = [env.regions.regions[s].description for s in env.regions.regions]
    check(descriptions == ["suggested from Box.Face1", ""], f"description kept per entry, '' by default: {descriptions}")

    print("[2] SEM.SURFACE.REMOVE_MEMBER")
    before = state()
    undone("remove Box.Face4 from Wall", env.run("SEM.SURFACE.REMOVE_MEMBER", region=wall, members=["Box.Face4"]), before)
    refused("removing a face that is not a member",
            env.run("SEM.SURFACE.REMOVE_MEMBER", quiet=True, region=wall, members=["Box.Face1"]), before, "Box.Face1")
    refused("removing every member", env.run("SEM.SURFACE.REMOVE_MEMBER", quiet=True, region=inlet,
                                              members=["Box.Face1", "Box.Face2"]), before, "SEM.REGION.DELETE")

    print("[3] SEM.REGION.SET_COLOR")
    undone("colour both", env.run("SEM.REGION.SET_COLOR", regions=[inlet, wall], color=[1.0, 0.0, 0.0]), before)
    refused("a colour above 1", env.run("SEM.REGION.SET_COLOR", quiet=True, regions=[inlet], color=[2, 0, 0]),
            before, "color")

    print("[4] SEM.REGION.DELETE")
    r = env.run("SEM.REGION.DELETE", regions=[inlet])
    released = ids(r, "semantic_regions_deleted", "released_faces") if r.succeeded else r.message
    check(released == ["regionedit#Box.Face1", "regionedit#Box.Face2"], f"Inlet's faces are released: {released}")
    undo = env.run("DOC.HISTORY.UNDO")
    check(undo.succeeded and state() == before, f"one DOC.HISTORY.UNDO restores Inlet exactly ({undo.message})")
    refused("an unknown region", env.run("SEM.REGION.DELETE", quiet=True, regions=[inlet.replace(inlet[-4:], "0000")]),
            before, "region")
    print("[5] BUG-1901: a member naming no object, or a face the object lacks, is refused on every add path")
    before = state()
    refused("SEM.SURFACE.CREATE with Box.Face99", env.run("SEM.SURFACE.CREATE", quiet=True, name="Ghost face",
                                                         members=["Box.Face99"]), before, "do not exist")
    refused("SEM.SURFACE.CREATE with Ghost.Face1", env.run("SEM.SURFACE.CREATE", quiet=True, name="Ghost body",
                                                          members=["Ghost.Face1"]), before, "no object named")
    refused("SEM.SURFACE.CREATE.BATCH with Box.Face7",
            env.run("SEM.SURFACE.CREATE.BATCH", quiet=True, regions=[{"name": "Seventh", "members": ["Box.Face7"]}]),
            before, "do not exist")
    refused("SEM.SURFACE.ADD_MEMBER with Box.Face9",
            env.run("SEM.SURFACE.ADD_MEMBER", quiet=True, region=wall, members=["Box.Face9"]), before, "do not exist")
    finish("REGION_EDIT_OPS")


main()
