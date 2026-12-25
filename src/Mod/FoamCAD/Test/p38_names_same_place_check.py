# SPDX-License-Identifier: LGPL-2.1-or-later
"""A face keeps its name when another body has a face at the same coordinates of its own (F-21-4).

Bodies in moved parts, copies and linked copies of one part, nested parts; named, edited, copied, saved and opened again.
Every face has a region of its own, so a name that goes to another face or body is seen. A new size of a body changes its
own faces, which may be asked about: the answer must be the one the same body gets when it is alone in the model.
Run: Distribution/run_checks.py --filter p38_names_same_place_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_export_cases as cases  # noqa: E402
from p38_export_cases import FAR, TIPPED, TURNED, FoamApp, at, box, check, link, mm, part  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.revision import persistence  # noqa: E402


def twins(doc, size=cases.SIZE):
    """Two bodies with the same coordinates of their own, one in a moved part."""
    part(doc, "Held", TURNED, box(doc, "Inner"))
    box(doc, "Original", size=size)


def two_copies(doc):
    for name, placement in (("P", TURNED), ("Q", FAR)):
        part(doc, name, placement, box(doc, "In" + name))


def links(doc):
    source = part(doc, "P", TURNED, box(doc, "InP"))
    link(doc, "L", source, FAR)
    link(doc, "M", source, TIPPED)


def linked_bodies(doc):
    source = box(doc, "InP")
    part(doc, "P", TURNED, source, link(doc, "L", source, FAR), link(doc, "M", source, TIPPED))


def nested(doc):
    part(doc, "Q", TURNED, part(doc, "P", TIPPED, box(doc, "InP")), part(doc, "R", FAR, box(doc, "InR")))
    box(doc, "Loose")


MODELS = {  # {label: (build, bodies to name, body to edit, named bodies the edit changes)}
    "a body in a moved part and its twin": (twins, ("Inner", "Original"), "Inner", ("Inner",)),
    "one face at the same place": (lambda doc: twins(doc, (80, 50, 40)), ("Inner", "Original"), "Inner", ("Inner",)),
    "two parts with the same body": (two_copies, ("InP", "InQ"), "InQ", ("InQ",)),
    "linked copies of a part": (links, ("L", "M"), "InP", ("L", "M")),
    "linked copies of a body": (linked_bodies, ("L", "M"), "InP", ("L", "M")),
    "nested moved parts": (nested, ("InP", "InR", "Loose"), "InP", ("InP",)),
}
SIZES = (("Height", 55), ("Length", 70))


def named(model):
    """{region name: (its faces, does it need review)}"""
    out = {}
    for region in model.regions.regions.values():
        members = model.regions.membership(region.sem_id, model.graph.head).members
        out[region.display_name] = (sorted("%s.%s" % (m.object_name, m.subelement) if m.subelement else m.object_name
                                          for m in members), region.review_state.value)
    return out


def wrong(model, wanted):
    now = named(model)
    return {name: now.get(name) for name, faces in wanted.items() if now.get(name, ("",))[0] != faces
            or now[name][1] in ("pending_review", "invalidated")}


def run(label, model, wanted, op, **params):
    result = model.run(op, **params)
    left = wrong(model, wanted)
    check(label, result.succeeded and not left, "%s %s" % (result.message, left))


def give_names(label, model, bodies):
    wanted, answers = {}, []
    for body in bodies:
        faces = len(cases.Part.getShape(model.doc.getObject(body)).Faces)
        for n in range(1, faces + 1):
            name = "%s_%d" % (body, n)
            wanted[name] = ["%s.Face%d" % (body, n)]
            answers.append(model.run("SEM.SURFACE.CREATE", name=name, role="wall", members=wanted[name]))
        wanted["v" + body] = [body]
        answers.append(model.run("SEM.VOLUME.CREATE", name="v" + body, role="solid_volume", members=[body]))
    refused = [a.message for a in answers if not a.succeeded]
    check(label + ": every name is taken at once", not refused and not wrong(model, wanted),
          "%d refused, %s; %s" % (len(refused), refused[:1], wrong(model, wanted)))
    return wanted


def reopened(model):
    path = os.path.join(tempfile.mkdtemp(), "names.foamcad")
    history.save_to_document(model.facade)
    model.doc.saveAs(path)
    FoamApp.closeDocument(model.doc.Name)
    again = cases.Model()
    FoamApp.closeDocument(again.doc.Name)
    again.doc = FoamApp.openDocument(path)
    again.graph, journal = history.load_from_document(again.doc)
    again.regions = persistence.load_from_document(again.doc)
    again.facade = cases.Facade(graph=again.graph, regions=again.regions, document=again.doc, journal=journal,
                                capabilities=cases.CapabilityRegistry.from_csv())
    cases.register_families(again.facade)
    return again


def states(model, body):
    """What each name of a body holds, and its review state: "1 unreviewed, 2 pending_review, ..." """
    now = named(model)
    return ", ".join("%s %s" % ("+".join(now["%s_%d" % (body, n)][0]).replace(body + ".Face", ""), now["%s_%d" % (body, n)][1])
                     for n in range(1, 7))


def sizes(model, edited, changed):
    """The states of the changed bodies after each new size, and after the file is opened again."""
    out = []
    for prop, value in SIZES:
        model.run("CAD.FEATURE.SET", object=edited, property=prop, value=mm(value))
        out.append([states(model, body) for body in changed])
        model = reopened(model)
        out.append([states(model, body) for body in changed])
    return model, out


def models():
    def lone(reopen):
        model = cases.Model(lambda doc: part(doc, "Held", TURNED, box(doc, "Alone")))
        give_names("control, a body alone", model, ("Alone",))
        if reopen:
            model = reopened(model)
            model.run("SEM.VOLUME.CREATE", name="again", role="solid_volume", members=["Alone"])
        model, out = sizes(model, "Alone", ("Alone",))
        model.close()
        return out

    fresh, alone = lone(False), lone(True)
    check("control, a body alone: its names stay on it", "Alone" not in str(alone), alone)
    check("control, a body alone: a file opened again answers as one that was not", fresh == alone,
          "not: %s; opened again: %s" % (fresh, alone))
    for label, (build, bodies, edited, changed) in MODELS.items():
        model = cases.Model(build)
        wanted = give_names(label, model, bodies)
        model = reopened(model)
        left = wrong(model, wanted)
        check(label + ": saved and opened again", not left, left)
        run(label + ": a body named after that", model, wanted, "SEM.VOLUME.CREATE", name="again", role="solid_volume",
            members=[bodies[0]])
        model, after = sizes(model, edited, changed)
        for step, (got, want) in zip(("a height", "opened again", "a length", "opened again after it"), zip(after, alone)):
            check("%s: %s, as for a body alone" % (label, step), all(one == want[0] for one in got), "%s; alone: %s" % (got, want[0]))
        others = {n: f for n, f in wanted.items() if not any(n.startswith(b + "_") for b in changed)
                  and n[1:] not in changed}
        check(label + ": the names of the other bodies are not touched", not wrong(model, others), wrong(model, others))
        model.close()


def a_new_twin():
    """A body gets the place of a named one, or a copy of it is made."""
    model = cases.Model(lambda doc: twins(doc, (80, 50, 40)))
    wanted = give_names("a second body", model, ["Inner"])
    run("the other body gets the size of the named one", model, wanted, "CAD.FEATURE.SET", object="Original",
        property="Length", value=mm(100))
    run("a copy of the named body at its own place", model, wanted, "CAD.OBJECT.COPY", objects=["Inner"])
    model.close()


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    raise SystemExit(cases.finish([models, a_new_twin]))
