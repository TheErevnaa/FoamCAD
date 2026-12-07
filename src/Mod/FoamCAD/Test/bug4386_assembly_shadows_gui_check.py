# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4386: an assembly with joint markers opens with real-time shadows on, and draws both.

Run with ``Distribution/gui_evidence.py --script Test/bug4386_assembly_shadows_gui_check.py``; the session record is
the result. The fixture (``BUG4386_FIXTURE``: a folder holding W4a-A1.foamcad and its part files, saved with shadows
on) is copied afresh for every open. Before the fix the first frame crashed (access violation in
SoSeparator::GLRenderInPath): the shadow maps queued annotation paths from their own scene, which the view replayed.
Five opens: each must draw the shadows, and the joint markers must show (the frame changes when they are hidden).
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import OUT, Gui, check, finish, frame, note, settle  # noqa: E402

import FoamApp  # noqa: E402
from Gui.scene_fx import nodes, rig  # noqa: E402

FIXTURE = Path(os.environ.get("BUG4386_FIXTURE")
               or r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\fixtures\bug4253-a1")
OPENS = 5


def fresh_copy(n):
    folder = Path(tempfile.mkdtemp(prefix="bug4386_%d_" % n))
    for item in FIXTURE.glob("*.foamcad"):
        shutil.copy2(item, folder / item.name)
    return folder / "W4a-A1.foamcad"


def drawn_effects(view, timeout_s=8.0):
    """The scene effects the view draws, once real-time shadows are among them (or the time is up)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline and "shadows" not in rig.effects_in(view):
        settle(50)
    settle(250)
    return set(rig.effects_in(view))


def joints(doc):
    return [o for o in doc.Objects if hasattr(o, "JointType") or o.Name.startswith("GroundedJoint")]


def changed_pixels(a, b):
    count = 0
    for y in range(0, a.height(), 2):
        for x in range(0, a.width(), 2):
            if a.pixel(x, y) != b.pixel(x, y):
                count += 1
    return count


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(200)


def run():
    check((FIXTURE / "W4a-A1.foamcad").is_file(), "fixture %s exists" % FIXTURE)
    for n in range(1, OPENS + 1):
        path = fresh_copy(n)
        doc = FoamApp.openDocument(str(path))
        settle(500)
        views = nodes.views_of(doc)  # the fixture also has a drawing page, which may be the active view
        check(len(views) > 0, "open %d: the document has a 3D view" % n)
        view = views[0]
        Gui.getMainWindow().setActiveWindow(view)
        view.fitAll()
        effects = drawn_effects(view)
        note("open %d: effects drawn: %s" % (n, sorted(effects)))
        check("shadows" in effects, "open %d: the view draws real-time shadows" % n)
        marks = [j for j in joints(doc) if j.ViewObject is not None and j.ViewObject.Visibility]
        check(len(marks) > 0, "open %d: %d joint markers are shown" % (n, len(marks)))
        shown = frame(view)
        shown.save(str(OUT / ("bug4386_open%d.png" % n)))
        for j in marks:
            j.ViewObject.Visibility = False
        settle(300)
        hidden = frame(view)
        for j in marks:
            j.ViewObject.Visibility = True
        settle(300)
        again = frame(view)
        diff = changed_pixels(shown, hidden)
        note("open %d: %d sampled pixels change when the joint markers are hidden" % (n, diff))
        check(diff > 20, "open %d: the joint markers are drawn (frame changes without them)" % n)
        check(changed_pixels(shown, again) <= 20, "open %d: showing them again restores the frame" % n)
        close_all()


try:
    run()
except Exception as exc:
    check(False, "raised %r" % exc)
finally:
    finish("BUG-4386 ASSEMBLY SHADOWS GUI CHECK")
