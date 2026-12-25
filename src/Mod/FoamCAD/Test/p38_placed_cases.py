# SPDX-License-Identifier: LGPL-2.1-or-later
"""Models for the PLAN-038 placement checks (p38_placed_*_check): the same bodies at the same places of the model, held
in five ways. The wanted numbers are calculated, so every way must give them.

Controls (nothing above the body is moved): "loose part" (the body holds the whole placement, in a Part at the origin)
and "loose body" (a Body, the same). Moved: "moved part" (the body is tipped inside a moved, turned Part), "nested
part" (that in a second moved, turned Part) and "nested body" (a tipped Body in such a Part)."""
import os
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if (HERE / "foamcad").is_dir() and str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V, R, PL = FoamApp.Vector, FoamApp.Rotation, FoamApp.Placement
LIMIT_S = 170
CONTROLS = ("loose part", "loose body")
MOVED = ("moved part", "nested part", "nested body")
ALL = CONTROLS + MOVED
#: For cases with picked faces or shapes that are not boxes: a Body numbers its faces its own way
SHAPES = ("loose part", "moved part", "nested part")
#: The bodies of one model are tipped differently, so no two of them share a frame
TIPS = (PL(V(10, 0, 0), R(V(1, 0, 0), 90)), PL(V(0, -20, 5), R(V(0, 1, 0), 90)), PL(V(300, 3, 0), R(V(0, 0, 1), 180)))
OUTER = PL(V(100, 200, 30), R(V(0, 0, 1), 30))
passed = failed = 0


def at(x=0, y=0, z=0, axis=None, angle=0):
    return PL(V(x, y, z), R(V(*axis), angle) if axis else R())


def mm(v):
    return Quantity(float(v), "mm")


def check(label, condition, detail=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or not detail else ": %s" % (detail,)),
          flush=True)


def _watch():
    time.sleep(LIMIT_S)
    print("[FAIL] the check did not end within %d s" % LIMIT_S, flush=True)
    os._exit(3)


def finish(parts):
    """Run *parts*; the exit code: 1 when a line failed or a part broke off."""
    threading.Thread(target=_watch, daemon=True).start()
    for part_ in parts:
        try:
            part_()
        except Exception:  # noqa: BLE001 - reported, and the other parts still run
            check("%s ran to the end" % part_.__name__, False, traceback.format_exc())
    print("%d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


class Model:
    count = 0

    def __init__(self, held):
        Model.count += 1
        self.held, self.tipped = held, 0
        self.doc = FoamApp.newDocument("P38p%d" % Model.count)
        self.graph, self.n = RevisionGraph(root_actor="user"), 0
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def put(self, name, what, world=None, tip=None):
        """The object *name* standing at *world*; *what* is a box size (x, y, z) or a shape; *tip* picks one of TIPS."""
        world = world or PL()
        tip = TIPS[self.tipped % len(TIPS) if tip is None else tip]
        self.tipped += 1
        body = self.held.endswith("body")
        if body:
            obj = self.doc.addObject("PartDesign::Body", name)
            feature = obj.newObject("PartDesign::AdditiveBox", name + "_in")
            feature.Length, feature.Width, feature.Height = what
        else:
            obj = self.doc.addObject("Part::Feature", name)
            obj.Shape = Part.makeBox(*what) if isinstance(what, tuple) else what
        own = world if self.held in CONTROLS else tip
        obj.Placement = own
        above = world.multiply(own.inverse())
        holder = self.doc.addObject("App::Part", name + "_part")
        holder.addObject(obj)
        if self.held.startswith("nested"):
            outer = self.doc.addObject("App::Part", name + "_outer")
            outer.addObject(holder)
            outer.Placement, holder.Placement = OUTER, OUTER.inverse().multiply(above)
        else:
            holder.Placement = above
        self.doc.recompute()
        return obj

    def top(self, name, size, world):
        """A box at the top level, whatever holds the other bodies."""
        obj = self.doc.addObject("Part::Box", name)
        obj.Length, obj.Width, obj.Height = size
        obj.Placement = world
        self.doc.recompute()
        return obj

    def run(self, op, /, **params):
        self.n += 1
        return self.facade.execute(Command(
            command_id=op, actor=Actor.USER, source=Source.GUI, expected_revision=self.graph.head,
            idempotency_key="p38p-%s-%d" % (self.doc.Name, self.n), params=params))

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


class Refused(Exception):
    pass


def payload(result, kind):
    if not result.succeeded:
        raise Refused(str(result.message)[:300])
    return next(a.payload for a in result.artifacts if a.kind == kind)


def made(model, result, prefix=""):
    """The first object with a shape the command made whose name begins with *prefix*."""
    if not result.succeeded:
        raise Refused(str(result.message)[:300])
    for ref in result.created:
        obj = model.doc.getObject(ref.identifier)
        if obj is not None and obj.Name.startswith(prefix) and getattr(obj, "Shape", None) is not None:
            return obj
    raise Refused("made only %s" % [c.identifier for c in result.created])


def world(obj):
    """The shape of *obj* where the model shows it (stock FreeCAD calls only)."""
    shape = obj.Shape.copy()
    above = obj.getGlobalPlacement().multiply(obj.Placement.inverse())
    shape.transformShape(above.toMatrix(), True)
    return shape


def box(shape):
    b = shape.optimalBoundingBox(False, False)
    return [b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax]


def bounds(value):
    """[min, max] of a reported box."""
    return list(value["min"]) + list(value["max"])


def same(got, want, tolerance):
    if isinstance(want, bool) or isinstance(want, (str, type(None))):
        return got == want
    if isinstance(want, (list, tuple)):
        return isinstance(got, (list, tuple)) and len(got) == len(want) and all(
            same(g, w, tolerance) for g, w in zip(got, want))
    return isinstance(got, (int, float)) and abs(got - want) <= tolerance


def short(value):
    if isinstance(value, (list, tuple)):
        return [short(v) for v in value]
    return round(value, 2) + 0.0 if isinstance(value, float) else value


def case(label, build, act, want, held=ALL, tolerance=0.01):
    """*act*(model) must return *want* (a dict) in every way *held*; one line each."""
    for way in held:
        model = Model(way)
        name = "%s, %s%s" % (label, way, " (control)" if way in CONTROLS else "")
        try:
            build(model)
            got = act(model)
        except Refused as exc:
            check(name, want is Refused, "refused: %s" % exc)
        except Exception:  # noqa: BLE001 - one broken case must not hide the others
            check(name, False, traceback.format_exc()[-900:])
        else:
            if want is Refused:
                check(name, False, "accepted: %s" % short(list(got.values()) if isinstance(got, dict) else got))
            else:
                wrong = {k: "%s, wanted %s" % (short(got.get(k)), short(w)) for k, w in want.items()
                         if not same(got.get(k), w, tolerance)}
                check(name, not wrong, "; ".join("%s %s" % kv for kv in wrong.items()))
        finally:
            model.close()


def wanted_to_run(name):
    """Whether the check file *name* is the script (FoamCADCmd imports it as a module, run_checks executes it by its path) and not imported by a test."""
    return name == "__main__" or any(a.replace("\\", "/").rsplit("/", 1)[-1] == name + ".py" for a in sys.argv)
