# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4766: a preference changed in the session reaches the next operation, also when a pool worker runs it (FoamCADCmd).

The worker is running before the preferences change. The same drawing view and the same Boolean are made in this
process and through the scheduler; both must follow the preferences, again after they are changed back.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from changeset_canon import check, finish  # noqa: E402
from sched_pool_support import Rig  # noqa: E402

import FoamApp  # noqa: E402


def group(name):
    return FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/" + name)


SETTINGS = (("TechDraw/HLR", "Bool", "SmoothViz"), ("TechDraw/HLR", "Bool", "SeamViz"),
            ("TechDraw/General", "Float", "FocusDistance"), ("Part/Boolean", "Bool", "RefineModel"))


def stored(path, kind, name):
    return next((v for _k, n, v in (group(path).GetContents() or ()) if n == name), None)


def put(path, kind, name, value):
    getattr(group(path), "Rem" + kind)(name) if value is None else getattr(group(path), "Set" + kind)(name, value)


before = {s: stored(*s) for s in SETTINGS}
rig = Rig(workers=1)
try:
    def run(route, op, **params):
        command = rig.cmd(op, **params)
        if route == "here":
            return rig.facade.execute(command)
        check(rig.sched.classify(command) == "routed", "%s goes to a worker" % op)
        receipt = rig.sched.submit(command)
        rig.pump(lambda: receipt.done)
        return receipt

    def make(route, tag):
        known = {o.Name for o in rig.doc.Objects}
        for name, size in (("A" + tag, 20), ("B" + tag, 8)):
            rig.facade.execute(rig.box(name, size))
        run(route, "CAD.BOOLEAN.CUT", base="A" + tag, tool="B" + tag, name="Cut" + tag)
        rig.facade.execute(rig.cmd("DRAWING.NEW_SHEET", name="Sheet" + tag))
        new = [o for o in rig.doc.Objects if o.Name not in known]
        sheet = next(o.Name for o in new if o.TypeId == "TechDraw::DrawPage")
        run(route, "DRAWING.VIEW.BASE", sheet=sheet, source=["A" + tag], name="V" + tag)
        new = [o for o in rig.doc.Objects if o.Name not in known]
        view = next(o for o in new if o.TypeId.startswith("TechDraw::DrawViewPart"))
        cut = next(o for o in new if o.TypeId == "Part::Cut")
        return bool(view.SmoothVisible), bool(view.SeamVisible), round(float(view.Focus), 3), bool(cut.Refine)

    for turn, wanted in enumerate(((False, True, 222.0, False), (True, False, 140.0, True))):
        for setting, value in zip(SETTINGS, wanted):
            put(*setting, value)
        here, there = make("here", "Here%d" % turn), make("worker", "There%d" % turn)
        print("NOTE wanted %s; in this process %s; through a worker %s" % (wanted, here, there), flush=True)
        check(here == wanted, "turn %d: in this process the view and the cut follow the preferences" % turn)
        check(there == here, "turn %d: a worker gives the same (smooth, seam, focus, refine)" % turn)
    try:
        from foamcad.cad import worker_preferences
        began = time.perf_counter()
        sent = worker_preferences.export()
        print("NOTE export: %d groups, %d values, %.2f ms" % (len(sent), sum(map(len, sent.values())),
                                                              (time.perf_counter() - began) * 1000), flush=True)
    except ImportError:
        pass
finally:
    for setting, value in before.items():
        put(*setting, value)
    rig.close()
finish("bug4766_worker_preferences_check")
