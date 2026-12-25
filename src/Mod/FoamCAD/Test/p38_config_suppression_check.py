# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-12-22, -23, -28, -29 (PLAN-038): a suppression taken away is taken out of the model, whatever set it.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_config_suppression_check.py

A box of 8000 mm3 with a Pull of 5 mm on top (12000 mm3). K1 lists nothing, K2 suppresses the Pull. Whatever takes
the last suppression away (an update, a design table, the delete of a configuration), the model is what the active
configuration says. CAD.FEATURE.SUPPRESS and DIRECT.STACK.SUPPRESS each take back what the other one set, or refuse and
name the other. Judged by [PASS]/[FAIL] lines.
"""
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p38_param_drivers_check import Model, close, mm  # noqa: E402

from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.facade import history  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import configs  # noqa: E402

FULL, PLAIN = 12000.0, 8000.0
_failures = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)


class Part(Model):
    def __init__(self, both=False):
        super().__init__()
        register_direct(self.facade)
        register_naming(self.facade)
        for name, handler in history.HANDLERS.items():
            self.facade.register(name, handler)
        box = self.doc.addObject("Part::Box", "Block")
        box.Length, box.Width, box.Height = 40, 20, 10
        self.doc.recompute()
        top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
        self.ok("DIRECT.PULL.PLANAR", base="Block", faces=[top], distance=mm(5))
        self.pull = next(o for o in self.doc.Objects if hasattr(o, "Suppressed"))
        self.ok("PARAM.REGISTER", name="p", value=mm(1))
        self.ok("PARAM.CONFIG.ADD", name="K1", suppressed=[self.pull.Name] if both else [])
        self.ok("PARAM.CONFIG.ADD", name="K2", suppressed=[self.pull.Name])
        self.ok("PARAM.CONFIG.ACTIVATE", name="K2")

    def row_of(self, name):
        return next(list(r["suppressed"]) for r in configs.rows(self.regions) if r["name"] == name)

    @property
    def volume(self):
        shape = self.pull.Shape  # a feature held by CAD.FEATURE.SUPPRESS has no shape
        return PLAIN if shape.isNull() else round(shape.Volume, 3)


def control():
    part = Part()
    check(part.volume == PLAIN, "control: K2 active, the Pull is suppressed (%s)" % part.volume)
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    check(part.volume == FULL, "control: K1 active, the Pull is back (%s)" % part.volume)


def update():
    part = Part()
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[])
    check(part.volume == FULL, "last tick taken out of the active K2: the Pull is back (%s)" % part.volume)
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    check(part.volume == FULL, "and K1 after it (%s)" % part.volume)


def undo():
    part = Part()
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[])
    part.ok("DOC.HISTORY.UNDO")
    check(part.volume == PLAIN and part.row_of("K2") == [part.pull.Name], "undo: suppressed again, model and row (%s, %s)"
          % (part.volume, part.row_of("K2")))
    part.ok("DOC.HISTORY.REDO")
    check(part.volume == FULL and part.row_of("K2") == [], "redo: back, model and row (%s)" % part.volume)


def both():
    part = Part(both=True)
    part.ok("PARAM.CONFIG.UPDATE", name="K1", suppressed=[])
    check(part.volume == PLAIN, "control: K1 is not active, K2 still suppresses (%s)" % part.volume)
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[])
    check(part.volume == FULL, "then K2 as well: the Pull is back (%s)" % part.volume)


def table():
    part = Part()
    part.ok("PARAM.CONFIG.FROM_TABLE", table="name,suppressed\nK2,\n")
    listed = part.row_of("K2")
    part.ok("PARAM.CONFIG.ACTIVATE", name="K2")
    check(part.volume == (PLAIN if listed else FULL), "design table with an empty cell, then K2: row %s, volume %s"
          % (listed, part.volume))


def delete():
    part = Part()
    part.ok("PARAM.CONFIG.DELETE", name="K1")
    result = part.run("PARAM.CONFIG.DELETE", name="K2")
    told = any(part.pull.Name in str(w) for w in result.warnings or ())
    check(not result.succeeded or part.volume == FULL or told, "the last configuration deleted: the Pull is back, or the "
          "answer names it as suppressed (%s, %s)" % (part.volume, list(result.warnings or ())))
    part.ok("PARAM.CONFIG.ADD", name="K3")
    part.ok("PARAM.CONFIG.ADD", name="K4", values={"p": mm(2)})
    part.ok("PARAM.CONFIG.ACTIVATE", name="K4")
    check(part.volume == FULL or told, "nor does a new configuration hide it (%s)" % part.volume)


def by_hand():
    part = Part()
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[])
    part.ok("CAD.FEATURE.SUPPRESS", object=part.pull.Name, suppressed=True)
    part.ok("PARAM.REGENERATE", values={"p": mm(3)})
    check(part.volume == PLAIN, "control: a feature the user suppresses in the tree stays so (%s)" % part.volume)


def deleted():
    """F-12-28: a deleted feature does not stop the configurations. F-12-29: a new one of its name gets no tick."""
    part = Part()
    part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
    box, name = part.doc.getObject("Block"), part.pull.Name
    part.doc.removeObject(name)
    part.doc.recompute()
    for row in ("K2", "K1"):
        result = part.run("PARAM.CONFIG.ACTIVATE", name=row)
        check(result.succeeded, "the suppressed feature is deleted, %s activated (%s)" % (row, result.message[:90]))
    top = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
    part.ok("DIRECT.PULL.PLANAR", base="Block", faces=[top], distance=mm(2))
    part.pull = next(o for o in part.doc.Objects if hasattr(o, "Suppressed"))
    check(part.pull.Name == name and part.volume == 9600, "control: the new Pull has the old name (%s, %s)"
          % (part.pull.Name, part.volume))
    part.run("PARAM.CONFIG.ACTIVATE", name="K2")
    check(part.volume == 9600, "K2 activated: the new Pull stays (%s, row %s)" % (part.volume, part.row_of("K2")))


def two_commands():
    tree, edit = ("CAD.FEATURE.SUPPRESS", "object"), ("DIRECT.STACK.SUPPRESS", "target")
    for first in (tree, edit):
        for second in (tree, edit):
            part = Part()
            part.ok("PARAM.CONFIG.ACTIVATE", name="K1")
            part.ok("PARAM.CONFIG.UPDATE", name="K2", suppressed=[])
            part.ok(first[0], **{first[1]: part.pull.Name, "suppressed": True})
            down = part.volume
            result = part.run(second[0], **{second[1]: part.pull.Name, "suppressed": False})
            named = not result.succeeded and first[0] in result.message
            check((result.succeeded and part.volume == FULL) or named, "%ssuppressed by %s, restored by %s: %s, volume %s -> %s, "
                  "flag %s" % ("control: " if first is second else "", first[0], second[0],
                               "committed" if result.succeeded else result.message[:80], down, part.volume,
                               part.pull.Suppressed))


def main():
    for step in (control, update, undo, both, table, delete, by_hand, deleted, two_commands):
        print(step.__name__, flush=True)
        try:
            step()
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % step.__name__)
        close()
    print("\nRESULT: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
