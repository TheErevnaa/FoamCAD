# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4612 (plain CPython, source check): Undo of a drawing section view while its cut still ran.

The release crash (null read at TechDraw.pyd+0x11c9a5) is the inlined strlen of
`showProgressMessage(getNameInDocument(), ...)` in DrawViewSection::onSectionCutFinished: Undo had taken the
section out of the document, so getNameInDocument() was null when the cut thread finished. The hidden-line and
face slots of DrawViewPart have the same call. Each slot now returns, after clearing its wait flag and watcher,
when the view is no longer in the document. The slots are C++ that plain CPython cannot run; this checks them."""

from __future__ import annotations

import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "TechDraw" / "App"
SLOTS = (("DrawViewSection.cpp", "void DrawViewSection::onSectionCutFinished()", "QObject::disconnect(connectCutWatcher)"),
         ("DrawViewPart.cpp", "void DrawViewPart::onHlrFinished()", "waitingForHlr(false)"),
         ("DrawViewPart.cpp", "void DrawViewPart::onFacesFinished()", "waitingForFaces(false)"))
GUARD = "if (!isAttachedToDocument()) {"
NAMED = "showProgressMessage(getNameInDocument()"


def body(path, signature):
    text = path.read_text(encoding="utf-8")
    start = text.index(signature)
    return text[start:text.index("\n}\n", start)]


class DetachedViewSlots(unittest.TestCase):
    def setUp(self):
        if not APP.is_dir():
            self.skipTest("TechDraw sources are not in this tree")

    def test_each_finished_slot_returns_before_naming_a_view_undo_removed(self):
        for name, signature, cleared in SLOTS:
            with self.subTest(slot=signature):
                slot = body(APP / name, signature)
                self.assertIn(GUARD, slot, "no detached-view guard")
                guard = slot.index(GUARD)
                self.assertLess(guard, slot.index(NAMED), "the view's name is read before the guard")
                self.assertIn("return;", slot[guard:slot.index(NAMED)])
                self.assertLess(slot.index(cleared), guard, "the wait flag or watcher stays set on return")


if __name__ == "__main__":
    unittest.main()
