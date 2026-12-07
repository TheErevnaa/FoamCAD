# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2653: the Inspect dock's off-GUI shape measurements give byte-identical answers (FoamCADCmd).

QUERY.DOCUMENT_INVENTORY and QUERY.GEOMETRY_PROPERTIES answered with a `Measurements` provider whose records came
through the worker's path -- ``exportBinary`` on the GUI side, ``measure_worker.measure`` reading the file back, the
JSON answer -- must serialize to exactly the bytes of the same queries measured in place.
"""

import json
import os
import sys
import tempfile
import time
from importlib import util
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
for _name in tuple(sys.modules):  # this tree's kernel, not one an installed workbench preloaded
    if _name == "foamcad" or _name.startswith("foamcad."):
        del sys.modules[_name]

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.query import read_models  # noqa: E402
from foamcad.query.measure_worker import measure  # noqa: E402
from Host.preview_entry import read_binary  # noqa: E402 - the worker's own loader
from foamcad.query.read_models import ReadModels  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402

_spec = util.spec_from_file_location("query_jobs", MODULE / "Gui" / "query_jobs.py")  # stdlib-only module
query_jobs = util.module_from_spec(_spec)
_spec.loader.exec_module(query_jobs)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("[PASS] " if ok else "[FAIL] ") + name + (" -- " + detail if detail else ""))


class InlinePool:
    """`PreviewPool`'s submit/take/cancel, answering with the worker's own function (the transport is the pool's)."""

    def __init__(self):
        self.answer = None

    def submit(self, _key, request):
        source = Path(request["source"])
        asked = json.loads((source / "preview.json").read_text(encoding="utf-8"))
        assert asked["kind"] == "shape_measure" and (source / "snapshot.foamcad").exists()
        self.answer = json.loads(json.dumps(measure(asked, read_binary), allow_nan=False))  # what _answer writes and take reads
        return "ticket"

    def take(self, _ticket, cache_success=True):
        answer, self.answer = self.answer, None
        return answer

    def cancel(self):
        self.answer = None


def plate():
    body = Part.makeBox(120, 80, 12)
    for i in range(10):
        for j in range(6):
            body = body.cut(Part.makeCylinder(3, 12, FoamApp.Vector(10 + 11 * i, 10 + 11 * j, 0)))
    body = body.fuse(Part.makeSphere(9, FoamApp.Vector(60, 40, 12)))
    return body.removeSplitter()


def steel():
    """A stock material card with a density (BUG-2658), or None."""
    try:
        import Materials
    except ImportError:
        return None
    cards = sorted(Materials.MaterialManager().Materials.values(), key=lambda m: m.Name)
    for card in cards:
        if "steel" in card.Name.lower() and card.PhysicalProperties.get("Density"):
            return card
    return None


def run():
    doc = FoamApp.newDocument("BUG2653")
    big = doc.addObject("Part::Feature", "Plate")
    big.Shape = plate()
    big.Placement.Base = FoamApp.Vector(5, -3, 2)
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(10, 10, 10)
    doc.recompute()
    graph = RevisionGraph(root_actor="user")
    faces = big.Shape.countElement("Face")
    check("the plate is a large shape", faces > query_jobs.LARGE_FACES, "faces=%d" % faces)

    started = time.perf_counter()
    direct = ReadModels(document=doc, graph=graph)
    want_inventory = json.dumps(direct.document_inventory(), sort_keys=True, allow_nan=False)
    want_plate = json.dumps(direct.geometry_properties("Plate"), sort_keys=True, allow_nan=False)
    want_face = json.dumps(direct.geometry_properties("Plate.Face7"), sort_keys=True, allow_nan=False)
    direct_ms = (time.perf_counter() - started) * 1000

    with tempfile.TemporaryDirectory(prefix="bug2653-") as root:
        lane = query_jobs.MeasureJobs(InlinePool(), root)
        collecting = query_jobs.Measurements(lane, collect=True)
        ReadModels(document=doc, graph=graph, measurements=collecting).document_inventory()
        check("the collecting pass notes exactly the large shape", len(collecting.missing) == 1,
              "missing=%d" % len(collecting.missing))
        landed = []
        lane.submit(collecting.missing, ("doc", 1), lambda token, ok, msg: landed.append((token, ok, msg)))
        while lane.poll():
            pass
        check("the worker answer is stored and delivered", landed == [(("doc", 1), True, "")], repr(landed))

        class Counting(query_jobs.Measurements):
            asked = 0

            def measured(self, shape):
                found = super().measured(shape)
                if found is not None:
                    Counting.asked += 1
                return found

        provider = Counting(lane)
        models = ReadModels(document=doc, graph=graph, measurements=provider)
        got_inventory = json.dumps(models.document_inventory(), sort_keys=True, allow_nan=False)
        got_plate = json.dumps(models.geometry_properties("Plate"), sort_keys=True, allow_nan=False)
        got_face = json.dumps(models.geometry_properties("Plate.Face7"), sort_keys=True, allow_nan=False)
        check("the plate was answered from the worker's record", Counting.asked >= 5, "answers=%d" % Counting.asked)
        check("QUERY.DOCUMENT_INVENTORY is byte-identical", got_inventory == want_inventory,
              "%d vs %d bytes" % (len(got_inventory), len(want_inventory)))
        check("QUERY.GEOMETRY_PROPERTIES (body) is byte-identical", got_plate == want_plate,
              "%d vs %d bytes" % (len(got_plate), len(want_plate)))
        check("QUERY.GEOMETRY_PROPERTIES (face) is byte-identical", got_face == want_face,
              "%d vs %d bytes" % (len(got_face), len(want_face)))
        record = provider.measured(big.Shape)
        check("the record equals the direct computation",
              record == {"summary": read_models.shape_summary(big.Shape), "faces": read_models.face_rows(big.Shape)})

        moved = big.Shape.copy()
        moved.Placement.Base = FoamApp.Vector(0, 0, 50)
        check("a moved shape is not answered from the old record", provider.measured(moved) is None)

        # BUG-2658: mass properties at a typed density and at the object's material, off the GUI thread too.
        material = steel()
        check("a stock material with a density exists", material is not None)
        if material is not None:
            big.ShapeMaterial = material
            doc.recompute()
        want = {d: json.dumps(direct.geometry_properties("Plate", density=d), sort_keys=True, allow_nan=False)
                for d in ("2700", None)}
        check("the in-place answers carry mass properties",
              all('"mass_kg"' in text for text in want.values()) or material is None)
        collecting = query_jobs.Measurements(lane, collect=True)
        for d in want:
            ReadModels(document=doc, graph=graph, measurements=collecting).geometry_properties("Plate", density=d)
        densities = sorted(next(iter(collecting.wants.values()), {}).get("densities", ()))
        check("the collecting pass asks both densities", len(collecting.missing) == 1
              and len(densities) == (2 if material is not None else 1), repr(list(collecting.wants.values())))
        lane.submit(collecting.missing, ("doc", 2), lambda *a: None, collecting.wants)
        while lane.poll():
            pass

        class CountingMass(query_jobs.Measurements):
            asked = 0

            def measured_mass(self, shape, density):
                found = super().measured_mass(shape, density)
                if found is not None:
                    CountingMass.asked += 1
                return found

        models = ReadModels(document=doc, graph=graph, measurements=CountingMass(lane))
        for d, text in want.items():
            got = json.dumps(models.geometry_properties("Plate", density=d), sort_keys=True, allow_nan=False)
            check("QUERY.GEOMETRY_PROPERTIES mass at %s is byte-identical" % (d or "the material"), got == text,
                  "%d vs %d bytes" % (len(got), len(text)))
        check("the mass properties came from the worker's record", CountingMass.asked == len(want),
              "answers=%d" % CountingMass.asked)
        again = query_jobs.Measurements(lane, collect=True)
        ReadModels(document=doc, graph=graph, measurements=again).geometry_properties("Plate", density="8000")
        check("a new density is asked alone, without measuring the faces again",
              [w["summary"] for w in again.wants.values()] == [False]
              and [sorted(w["densities"]) for w in again.wants.values()] == [[8000.0]], repr(list(again.wants.values())))
    FoamApp.closeDocument(doc.Name)
    failed = [n for n, ok, _ in RESULTS if not ok]
    print("bug2653_query_measure_check: %d passed, %d failed (direct %.0f ms)"
          % (len(RESULTS) - len(failed), len(failed), direct_ms))
    return not failed


run()
