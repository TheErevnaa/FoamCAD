# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4626: Show on one body inside a hidden folder showed every hidden sibling too.

CAD.VISIBILITY.SET shows the folders a shown body sits in, and a folder's stock view provider shows (and hides) all
of its members with it (ViewProviderGroupExtension::extensionShow / extensionHide). Only the body asked for, and the
folders it needs to draw, are shown now; its siblings keep their hidden state.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_assembly_operations import Folder, FolderDoc, context  # noqa: E402

from foamcad.cad.assembly_operations import set_visibility  # noqa: E402


class _StockFolder(Folder):
    """Shows or hides all its members when it is shown or hidden, as ViewProviderGroupExtension does."""

    def __setattr__(self, name, value):
        changed = name == "Visibility" and bool(value) != bool(getattr(self, "Visibility", value))
        object.__setattr__(self, name, value)
        if changed:
            for member in self.Group:
                if bool(member.Visibility) != bool(value):
                    member.Visibility = value


class MemberShow(unittest.TestCase):
    def setUp(self):
        self.doc = FolderDoc()

    def body(self, name, folder):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape, obj.OutList, obj.Visibility = object(), [], False
        folder.addObject(obj)
        return obj

    def folder(self, name, parent=None):
        obj = _StockFolder(name, "App::DocumentObjectGroup")
        obj.OutList, obj.Visibility = [], False
        self.doc.Objects.append(obj)
        if parent is not None:
            parent.addObject(obj)
        return obj

    def show(self, *names):
        set_visibility(context(self.doc, "CAD.VISIBILITY.SET", objects=list(names), visible=True))

    def test_showing_one_member_of_a_hidden_folder_leaves_its_siblings_hidden(self):
        case = self.folder("Case")
        a, b, c = (self.body(n, case) for n in ("A", "B", "C"))
        self.show("B")
        self.assertEqual([case.Visibility, a.Visibility, b.Visibility, c.Visibility], [True, False, True, False])

    def test_the_folder_chain_is_shown_and_only_it(self):
        outer = self.folder("Outer")
        inner = self.folder("Inner", outer)
        other = self.folder("Other", outer)
        loose = self.body("Loose", outer)
        x, y = self.body("X", inner), self.body("Y", inner)
        z = self.body("Z", other)
        self.show("X")
        self.assertEqual([outer.Visibility, inner.Visibility, x.Visibility], [True, True, True])
        self.assertEqual([other.Visibility, loose.Visibility, y.Visibility, z.Visibility], [False] * 4)

    def test_two_members_at_different_depths(self):
        outer = self.folder("Outer")
        inner = self.folder("Inner", outer)
        x, y = self.body("X", inner), self.body("Y", inner)
        top, spare = self.body("Top", outer), self.body("Spare", outer)
        self.show("Top", "X")
        self.assertEqual([outer.Visibility, inner.Visibility, top.Visibility, x.Visibility], [True] * 4)
        self.assertEqual([spare.Visibility, y.Visibility], [False, False])

    def test_a_shown_sibling_stays_shown(self):
        case = self.folder("Case")
        a, b = self.body("A", case), self.body("B", case)
        object.__setattr__(a, "Visibility", True)  # shown on its own, the folder hidden
        self.show("B")
        self.assertEqual([case.Visibility, a.Visibility, b.Visibility], [True, True, True])


if __name__ == "__main__":
    unittest.main()
