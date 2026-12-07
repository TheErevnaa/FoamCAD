# SPDX-License-Identifier: LGPL-2.1-or-later
"""A save stages the FoamMesh section from the live facade's regions, also without the GUI lookup (plain CPython).

r43 (ERE-3, foammesh_handoff_check [4]): under FoamCADCmd the GUI never sets SESSION_LOOKUP, so the save read the
document's stored metadata, which a headless facade never writes. The table was empty, the section had no named
surface, and the staging dir was cleared down to handoff.json: FoamMesh/geometry.brep was missing from the file.
"""

import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from foamcad.publish import foammesh_handoff as fh  # noqa: E402


class _Doc:
    def __init__(self, name, transient):
        self.Name = name
        self.TransientDir = transient
        self.FileName = ""


class _Facade:
    def __init__(self, document, table):
        self.document = document
        self._regions = table
        self.head = "rev_live"
        self.bound = []

    def register(self, operation_id, handler):
        self.bound.append(operation_id)


class SaveUsesTheBoundFacade(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fmh-fix1-")
        self.doc = _Doc("fmh_fix1_doc", self.tmp)
        self.table = object()
        self.saved_lookup = fh.SESSION_LOOKUP
        fh.SESSION_LOOKUP = None   # FoamCADCmd: no GUI
        self.saved_build = fh.build_section
        self.seen = []

        def fake_build(doc, regions, rev, out, **_kw):
            self.seen.append((regions, rev))
            return {"validation": {"findings": []}}, None

        fh.build_section = fake_build

    def tearDown(self):
        fh.SESSION_LOOKUP = self.saved_lookup
        fh.build_section = self.saved_build
        fh._BOUND.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_register_all_makes_the_save_use_the_live_regions(self):
        from foamcad.publish import handlers

        facade = _Facade(self.doc, self.table)
        handlers.register_all(facade)
        self.assertIn("PUB.FOAMMESH_SECTION", facade.bound)
        self.assertEqual(fh.regions_and_revision(self.doc), (self.table, "rev_live"))
        fh.stage_section(self.doc)
        self.assertEqual(self.seen, [(self.table, "rev_live")])
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, fh.READY_MARKER)))

    def test_gui_lookup_still_wins(self):
        fh.remember_session(_Facade(self.doc, self.table))
        gui_table = object()
        gui = _Facade(self.doc, gui_table)
        fh.SESSION_LOOKUP = lambda doc: gui
        self.assertIs(fh.regions_and_revision(self.doc)[0], gui_table)

    def test_another_document_or_a_dead_facade_is_not_used(self):
        facade = _Facade(_Doc("fmh_fix1_doc", self.tmp), self.table)   # same name, another document
        fh.remember_session(facade)
        self.assertIsNone(fh._bound_session(self.doc))
        fh.remember_session(_Facade(self.doc, self.table))   # no reference kept: collected
        self.assertIsNone(fh._bound_session(self.doc))


if __name__ == "__main__":
    unittest.main()
