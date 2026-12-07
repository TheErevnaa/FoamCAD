# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2782: the isolation state is the document's facade journal, not a GUI-module global.

An MCP ``CAD.VISIBILITY.SET isolate=true`` writes the same journal entry as the Isolate command, so Exit Isolation
is enabled after it and shows what that isolate hid. Stubbed FoamApp/FoamGui; no FoamCAD process.
"""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import commands as gui_commands  # noqa: E402
    from Gui import commands_ux as ux  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def entry(command="CAD.VISIBILITY.SET", status="COMMITTED", source="mcp", modified=(), **params):
    return types.SimpleNamespace(command_id=command, status=status, source=source, params=params,
                                 modified=list(modified))


class Doc:
    Name = "Iso"

    def __init__(self, **visibility):
        self.objects = {name: types.SimpleNamespace(Name=name, Visibility=shown) for name, shown in visibility.items()}

    def getObject(self, name):  # noqa: N802 - FoamCAD API
        return self.objects.get(name)


ISOLATE_A = entry(objects=["A"], visible=True, isolate=True, modified=["object:A", "object:B", "object:C"])


class IsolateHiddenTests(unittest.TestCase):
    def test_the_newest_committed_isolate_names_what_it_hid(self):
        older = entry(objects=["B"], visible=True, isolate=True, modified=["object:A", "object:C"])
        journal = [older, ISOLATE_A, entry(objects=["C"], visible=False, modified=["object:C"]),
                   entry(objects=["C"], isolate=True, status="FAILED", modified=["object:A"]),
                   entry(command="CAD.BOX", modified=["object:Box"])]
        self.assertEqual(ux.isolate_hidden(journal), ["B", "C"])

    def test_no_isolate_is_not_isolated(self):
        self.assertEqual(ux.isolate_hidden([entry(objects=["A"], visible=False, modified=["object:A"])]), [])


class IsolatedNamesTests(unittest.TestCase):
    def setUp(self):
        self.doc = Doc(A=True, B=False, C=False)
        self.facade = types.SimpleNamespace(document=self.doc, journal=[ISOLATE_A])
        patcher = mock.patch.dict(gui_commands._SESSIONS, {self.doc.Name: self.facade})
        patcher.start()
        self.addCleanup(patcher.stop)
        ux._ISOLATE_CACHE.clear()

    def test_an_mcp_isolate_enables_exit_isolation(self):
        self.assertEqual(ux.isolated_names(self.doc), ["B", "C"])
        self.assertTrue(ux.is_isolated(self.doc))
        with mock.patch.object(ux.FoamApp, "ActiveDocument", self.doc):
            self.assertTrue(ux.ExitIsolation().IsActive())

    def test_exit_isolation_shows_what_the_isolate_hid(self):
        with mock.patch.object(ux.FoamApp, "ActiveDocument", self.doc), \
                mock.patch.object(ux, "_visibility") as visibility:
            ux.ExitIsolation().Activated()
        visibility.assert_called_once_with(objects=["B", "C"], visible=True)

    def test_shown_again_is_no_longer_isolated(self):
        self.doc.objects["B"].Visibility = True
        self.doc.objects["C"].Visibility = True  # an undo, a show, or Exit Isolation by any route
        self.assertFalse(ux.is_isolated(self.doc))

    def test_a_new_journal_entry_is_read(self):
        self.assertTrue(ux.is_isolated(self.doc))
        self.facade.journal.append(entry(objects=["B"], visible=True, isolate=True, modified=["object:B"]))
        self.doc.objects["B"].Visibility = True
        self.assertFalse(ux.is_isolated(self.doc))  # the newest isolate hid nothing that is still hidden
        self.facade.journal.pop()

    def test_isolate_stays_enabled_while_isolated_with_nothing_selected(self):
        # Exit Isolation hangs off Isolate's ribbon button; a disabled Isolate made its menu unreachable.
        with mock.patch.object(ux.FoamApp, "ActiveDocument", self.doc),                 mock.patch.object(ux.FoamGui.Selection, "hasSelection", return_value=False):
            self.assertTrue(ux.IsolateSelection().IsActive())
        self.doc.objects["B"].Visibility = True
        self.doc.objects["C"].Visibility = True
        with mock.patch.object(ux.FoamApp, "ActiveDocument", self.doc),                 mock.patch.object(ux.FoamGui.Selection, "hasSelection", return_value=False):
            self.assertFalse(ux.IsolateSelection().IsActive())

    def test_isolate_with_nothing_selected_exits_isolation(self):
        with mock.patch.object(ux.FoamApp, "ActiveDocument", self.doc),                 mock.patch.object(ux.FoamGui.Selection, "getSelection", return_value=[]),                 mock.patch.object(ux, "_visibility") as visibility:
            ux.IsolateSelection().Activated()
        visibility.assert_called_once_with(objects=["B", "C"], visible=True)

    def test_consumed_operands_are_not_shown_again(self):
        """BUG-3073: an isolate of a Cut hides its Base and Tool; Exit Isolation must not name them."""
        cut = types.SimpleNamespace(Name="Cut", TypeId="Part::Cut", isDerivedFrom=lambda *_: False)
        for name in ("B", "C"):
            self.doc.objects[name].InList = [cut]
        self.doc.objects["D"] = types.SimpleNamespace(Name="D", Visibility=False, InList=[])
        self.facade.journal = [entry(objects=["A"], visible=True, isolate=True,
                                     modified=["object:B", "object:C", "object:D"])]
        self.assertEqual(ux.isolated_names(self.doc), ["D"])
        with mock.patch.object(ux.FoamApp, "ActiveDocument", self.doc),                 mock.patch.object(ux, "_visibility") as visibility:
            ux.ExitIsolation().Activated()
        visibility.assert_called_once_with(objects=["D"], visible=True)

    def test_another_document_is_not_isolated(self):
        other = Doc(A=False)
        other.Name = "Other"
        with mock.patch.object(gui_commands, "session",
                               return_value=types.SimpleNamespace(document=other, journal=[])):
            self.assertFalse(ux.is_isolated(other))


if __name__ == "__main__":
    unittest.main()
