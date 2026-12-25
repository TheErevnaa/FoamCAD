# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-8-1: a drawing shows the part as it is after a feature replaced the body its views were made of.

Every view kind (base, projected, section, detail, auxiliary, broken) goes on to the result, as a view made new of the
result shows it, and a dimension gives the new length or asks for a review. A view made on purpose of an earlier state
stays. A drawing saved before PLAN-038 does not change when it is opened or recomputed: its views are named as out of
date until Refresh moves them and says so.

Run:  foamcadcmd Test/p38_drawing_follows_native_check.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import V, check, close, finish, mm  # noqa: E402
from p38_env import PULL, REPLACES, Opened, Session, flat, payload, section  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.drawing import assembly_handlers as AH  # noqa: E402

KINDS = ("Front", "Top", "Sec", "Aux", "Brk")


def edges(view):
    out = []
    while True:
        try:
            out.append(view.getEdgeByIndex(len(out)))
        except Exception:  # noqa: BLE001 - past the last one
            return out


def seen(view):
    """What the view shows: number of edges, width, height."""
    boxes = [e.BoundBox for e in edges(view)]
    if not boxes:
        return 0, 0.0, 0.0
    return (len(boxes), round(max(b.XMax for b in boxes) - min(b.XMin for b in boxes), 2),
            round(max(b.YMax for b in boxes) - min(b.YMin for b in boxes), 2))


def sources(view):
    return [o.Name for o in view.Source]


def longest(view):
    lengths = [e.Length for e in edges(view)]
    return "%s.Edge%d" % (view.Name, lengths.index(max(lengths)))


def start(length=100):
    env = Session("Drawing")
    env.must("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(length), width=mm(50), height=mm(20))
    env.must("CAD.PRIMITIVE.CREATE", kind="box", name="Tool", length=mm(20), width=mm(20), height=mm(60))
    env.doc.Tool.Placement.Base = V(-5, -5, -5)
    env.doc.recompute()
    env.sheet = payload(env.must("DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape"), "drawing_sheet")["sheet"]
    return env


def draw(env, source, tag=""):
    """One view of every kind; {kind: name}."""
    doc = env.doc
    front = "Front" + tag
    env.must("DRAWING.VIEW.BASE", sheet=env.sheet, source=source, direction="front", name=front, scale=1.0)
    env.must("DRAWING.VIEW.PROJECTED", base=front, direction="top", name="Top" + tag)
    env.must("DRAWING.VIEW.SECTION", base=front, axis="x", side="+", name="Sec" + tag)
    env.must("DRAWING.VIEW.AUXILIARY", base=front, edge=longest(doc.getObject(front)), name="Aux" + tag)
    env.must("DRAWING.VIEW.BROKEN", base=front, start=mm(30), end=mm(50), gap=mm(4), hide_base=False, name="Brk" + tag)


def agrees(env, title, result):
    """Every view shows what a view made new of `result` shows."""
    draw(env, result, "New")
    for kind in KINDS:
        view, new = env.doc.getObject(kind), env.doc.getObject(kind + "New")
        check(sources(view) == [result] and seen(view) == seen(new),
              f"{title}: {kind} shows {seen(view)} of {sources(view)}, meant {seen(new)} of {result}")


def replaced(title, command, params, name):
    env = start()
    doc = env.doc
    draw(env, "Plate")
    env.must("DRAWING.VIEW.DETAIL", base="Front", at=[mm(100), mm(0), mm(20)], radius=mm(12), name="Det")
    env.must("DRAWING.DIMENSION", view="Front", edge=longest(doc.Front), kind="length", name="Long")
    before = {kind: seen(doc.getObject(kind)) for kind in KINDS}
    env.must(command, **params(doc))
    check(sources(doc.Det) == [name], f"{title}: Det is of {sources(doc.Det)}, meant {name}")
    meant = max(e.Length for e in edges(doc.Front)) if sources(doc.Front) == [name] else doc.getObject(name).Shape.BoundBox.XLength
    value = doc.Long.getRawValue()
    check(doc.Long.FcSource == name and (close(value, meant, 0.01) or doc.Long.FcStatus != "ok"),
          f"{title}: the dimension of {doc.Long.FcSource} reads {value:.2f}, {doc.Long.FcStatus}; the length is {meant:.2f}")
    agrees(env, title, name)
    for _made in range(5):  # the views made for the comparison
        doc.undo()
    doc.undo()
    doc.recompute()
    check(doc.getObject(name) is None and all(sources(doc.getObject(k)) == ["Plate"] and seen(doc.getObject(k)) == before[k] for k in KINDS)
          and close(doc.Long.getRawValue(), 100, 1e-6) and doc.Long.FcStatus == "ok",
          f"{title}: Undo gives the views and the dimension back ({[(k, sources(doc.getObject(k)), seen(doc.getObject(k))) for k in KINDS]})")


def control():
    env = start()
    draw(env, "Plate")
    env.doc.Plate.Length = 130
    env.doc.recompute()
    agrees(env, "control: the plate itself 130 long", "Plate")


def twice():
    """A second feature on the result, and a view that was made on purpose of the state between them."""
    env = start()
    doc = env.doc
    draw(env, "Plate")
    env.must(PULL[0], **PULL[1](doc))
    env.must("DRAWING.VIEW.BASE", sheet=env.sheet, source="Plate", direction="front", name="Earlier", scale=1.0)
    env.must("CAD.CHAMFER", base="Pull", edges=[1], distance=mm(4))
    env.must("DRAWING.REFRESH")
    agrees(env, "Pull and Chamfer", "Chamfer")
    check(sources(doc.Earlier) == ["Plate"] and seen(doc.Earlier)[1] == 100,
          f"a view made of the replaced plate stays: {seen(doc.Earlier)} of {sources(doc.Earlier)}")
    check("Earlier" not in AH.stale_views(doc, doc.getObject(env.sheet)), "and it is not called out of date")


def deleted():
    env = start()
    doc = env.doc
    draw(env, "Plate")
    env.must(PULL[0], **PULL[1](doc))
    result = env.run("CAD.DELETE", quiet=True, objects=["Pull"])
    doc.recompute()
    check(result.succeeded and doc.getObject("Pull") is None, f"the Pull can be deleted ({result.message[:160]})")
    now = {kind: (sources(doc.getObject(kind)), seen(doc.getObject(kind))[1]) for kind in ("Front", "Top")}
    check(all(value == (["Plate"], 100) for value in now.values()), f"deleted: the views show the plate again ({now})")


def in_body():
    """A Body picked in the window gives the view its last feature; the next hole must show in it."""
    env = start()
    doc = env.doc
    env.must("CAD.HOLE", base="Plate", face="Face%d" % flat(doc.Plate, "z", 20), position=[mm(30), mm(25), mm(20)],
             diameter=mm(10), end_condition="through_all")
    for source in ("Body", "Hole"):
        env.must("DRAWING.VIEW.BASE", sheet=env.sheet, source=source, direction="top", name="Of" + source, scale=1.0)
    env.must("CAD.HOLE", base="Body", face="Face%d" % flat(doc.Body, "z", 20), position=[mm(70), mm(25), mm(20)],
             diameter=mm(8), end_condition="through_all")
    env.must("DRAWING.VIEW.BASE", sheet=env.sheet, source="Body", direction="top", name="New", scale=1.0)
    for name in ("OfBody", "OfHole"):
        view = doc.getObject(name)
        check(seen(view) == seen(doc.New), f"second hole in a Body: {name} shows {seen(view)}, meant {seen(doc.New)}")


def old_file():
    """Test/fixtures/p38_old_drawing.foamcad: a plate, its views and a dimension, then a Pull by 30; saved before PLAN-038."""
    path = Path(folder) / "old.foamcad"
    shutil.copy(Path(__file__).resolve().parent / "fixtures" / "p38_old_drawing.foamcad", path)
    env = Opened(FoamApp.openDocument(str(path)))
    doc = env.doc
    views = ("Front", "Front_Top", "Sec")

    def unchanged(when):
        now = [(name, sources(doc.getObject(name)), seen(doc.getObject(name))) for name in views]
        check(all(source == ["Plate"] for _n, source, _s in now) and seen(doc.Front)[1] == 100 and close(doc.Long.getRawValue(), 100, 1e-6),
              f"old drawing, {when}: as it was saved ({now})")
        stale = AH.stale_views(doc, doc.Sheet)
        check(set(views) <= set(stale), f"old drawing, {when}: its views are named as out of date ({stale})")

    unchanged("opened")
    for obj in doc.Objects:
        obj.touch()
    doc.recompute()
    unchanged("recomputed")
    result = env.must("DRAWING.REFRESH")
    now = [(name, sources(doc.getObject(name)), seen(doc.getObject(name))) for name in views]
    check(all(source == ["Pull"] for _n, source, _s in now) and seen(doc.Front)[1] == 130, f"old drawing: Refresh moves the views ({now})")
    told = " ".join(str(w) for w in result.warnings)
    check("Front" in told and "Plate" in told, f"old drawing: Refresh says so ({told[:200]!r})")
    check(close(doc.Long.getRawValue(), 130, 1e-3) or doc.Long.FcStatus != "ok",
          f"old drawing: the dimension reads {doc.Long.getRawValue():.2f}, {doc.Long.FcStatus}")
    check(not AH.stale_views(doc, doc.Sheet), "old drawing: nothing is out of date after it")


folder = tempfile.mkdtemp(prefix="foamcad-p38-drawing-")
try:
    section("control", control)
    for case, args in REPLACES.items():
        section(case, replaced, case, *args)
    section("two features", twice)
    section("deleted", deleted)
    section("in a Body", in_body)
    section("an old drawing", old_file)
finally:
    for open_doc in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(open_doc)
    shutil.rmtree(folder, ignore_errors=True)
finish("p38_drawing_follows_native_check")
