# SPDX-License-Identifier: LGPL-2.1-or-later
"""P24-W6C3: a link applied by change set (a routed command's adoption) must be shown.

``ViewProviderLink::updateData`` ignores every property while its object restores, and ``applyChangeSet`` restores
each object it writes. A file restore catches the link view up in ``finishRestoring()``, which the GUI document runs
on ``signalFinishRestoreObject``; ``afterApplyChangeSet`` emits it for link objects. Without it a routed
CAD.ASSEMBLY.INSERT / PLACE left the link drawing nothing (Test/assembly_mate_pick_gui_check.py). This reads the
source, so it runs without a build; the live side is that check.
"""
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
CHANGESET = SRC / "App" / "ChangeSet.cpp"


def _body(text, signature):
    start = text.index(signature)
    open_at = text.index(")\n{", start) + 2
    depth = 0
    for i in range(open_at, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[open_at:i + 1]
    raise AssertionError("unbalanced body of %s" % signature)


@unittest.skipUnless(CHANGESET.is_file(), "the core sources are not beside this tree (build copy)")
class ChangeSetLinkDisplay(unittest.TestCase):
    def setUp(self):
        self.text = CHANGESET.read_text(encoding="utf-8").replace("\r\n", "\n")

    def test_after_apply_finishes_the_restore_of_a_link(self):
        body = _body(self.text, "void Document::afterApplyChangeSet(")
        loop = body[body.index("for (auto obj : sorted)"):]
        # BUG-4078: a TechDraw template shares the condition
        self.assertRegex(loop, r"if \(obj->hasExtension\(LinkBaseExtension::getExtensionClassTypeId\(\)\)"
                               r"(\s*\|\|[^{]*)?\) \{\s*signalFinishRestoreObject\(\*obj\);")
        # after the object is finished (onDocumentRestored), as a file restore orders it
        self.assertLess(loop.index("obj->onDocumentRestored()"), loop.index("signalFinishRestoreObject"))
        self.assertIn('#include "Link.h"', self.text)


if __name__ == "__main__":
    unittest.main()
