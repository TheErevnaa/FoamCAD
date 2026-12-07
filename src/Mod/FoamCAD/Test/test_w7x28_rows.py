# SPDX-License-Identifier: LGPL-2.1-or-later
"""W7-X28 core rows, read from the core sources (the live side is Test/w7x28_rows_p24_gui_check.py).

* BUG-3499: Enter on the view finishes a polyline (commits the placed segments) as the right button does.
* BUG-3053: DocumentObserverPython does not wrap a view provider that is still being constructed.
* BUG-3301: the Start page's recent-files model reuses file stats and cached thumbnails for unchanged files.
* BUG-3061: the Part display queue draws a coarse preview before the fine background mesh.
* BUG-3505: ExtensionContainerPy does not answer Python special names (__setattr__...) from an extension.
"""

from __future__ import annotations

import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
LINESET = SRC / "Mod" / "Sketcher" / "Gui" / "DrawSketchHandlerLineSet.h"
OBSERVER = SRC / "Gui" / "DocumentObserverPython.cpp"
FILES = SRC / "Mod" / "Start" / "App" / "DisplayedFilesModel.cpp"
QUEUE = SRC / "Mod" / "Part" / "Gui" / "DisplayApplyQueue.cpp"
VPEXT = SRC / "Mod" / "Part" / "Gui" / "ViewProviderExt.cpp"
CONTAINER = SRC / "App" / "ExtensionContainerPyImp.cpp"


def body(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i + len(start))]


@unittest.skipUnless(LINESET.is_file(), "the core sources are not beside this tree (build copy)")
class W7X28Rows(unittest.TestCase):
    def test_3499_enter_finishes_the_polyline(self):
        text = LINESET.read_text(encoding="utf-8")
        keys = body(text, "void registerPressedKey", "\n    }\n")
        self.assertIn("SoKeyboardEvent::RETURN", keys)
        self.assertIn("SoKeyboardEvent::PAD_ENTER", keys)
        enter = keys[keys.index("SoKeyboardEvent::RETURN"):]
        self.assertIn("state() == SelectMode::SeekSecond", enter[:300])
        self.assertIn("quit();", enter[:900])
        self.assertIn("BUG-3499", keys)

    END = "\n    }\n"

    def test_4073_esc_and_double_click_end_the_chain_keeping_it(self):
        # BUG-4073 (owner D31): Esc ends the polyline as the right button does, keeping the placed segments; it
        # used to abort the whole chain (BUG-3141's cancelPolyline). A double click ends it too.
        text = LINESET.read_text(encoding="utf-8")
        keys = body(text, "void registerPressedKey", self.END)
        esc = keys[keys.index("SoKeyboardEvent::ESCAPE"):keys.index("SoKeyboardEvent::RETURN")]
        self.assertIn("quit();", esc)
        self.assertNotIn("abortCommand", esc)
        self.assertNotIn("cancelPolyline", text)
        place = body(text, "bool placeSegment(Base::Vector2d onSketchPos)", self.END)
        self.assertIn("onLastPoint(onSketchPos)", place[:400])
        last = body(text, "bool onLastPoint(Base::Vector2d onSketchPos)", self.END)
        self.assertIn("GeoId == previousCurve && PosId == previousPosId", last)
        self.assertIn("1e-6 * scale", last)

    def test_3053_no_wrapper_for_an_unattached_view_provider(self):
        text = OBSERVER.read_text(encoding="utf-8")
        self.assertIn("bool notAttachedYet(const Gui::ViewProvider& vp)", text)
        for slot in ("void DocumentObserverPython::slotBeforeChangeObject",
                     "void DocumentObserverPython::slotChangedObject"):
            b = body(text, slot, "\n}\n")
            self.assertIn("notAttachedYet(Obj)", b, slot)
            self.assertLess(b.index("notAttachedYet(Obj)"), b.index("getPyObject"), slot)
            self.assertLess(b.index("if (!prop_name)"), b.index("Base::PyGILStateLocker"), slot)

    def test_3301_unchanged_files_are_not_reparsed(self):
        text = FILES.read_text(encoding="utf-8")
        add = body(text, "::addFile(", "\n}\n")
        self.assertIn("_statsCache.constFind(filePath)", add)
        self.assertLess(add.index("_statsCache.constFind"), add.index("getFileInfo("))
        thumb = body(text, "loadDocumentThumbnail(", "\n}\n")
        self.assertLess(thumb.index("useCachedThumbnail"), thumb.index("ProjectFile"))

    def test_3061_coarse_preview_before_the_fine_mesh(self):
        text = QUEUE.read_text(encoding="utf-8")
        self.assertIn("DisplayCoarseFirst", text)
        self.assertIn("coarseParams(", text)
        self.assertIn("previewsApplied", text)
        built = body(text, "::onBuilt(", "\n}\n")
        self.assertIn("preview", built)
        vp = VPEXT.read_text(encoding="utf-8")
        self.assertIn("job->previewOf.lock() != displayJob", vp)

    def test_3505_special_names_are_not_taken_from_an_extension(self):
        text = CONTAINER.read_text(encoding="utf-8")
        b = body(text, "PyObject* ExtensionContainerPy::getCustomAttributes", "\n}\n")
        guard = b.index("if (attr[0] == '_' && attr[1] == '_')")
        self.assertLess(b.index('Base::streq(attr, "__dict__")'), guard)  # __dict__ still merges the extensions
        self.assertLess(guard, b.index("PyObject_GenericGetAttr(obj, nameobj)"))


if __name__ == "__main__":
    unittest.main()
