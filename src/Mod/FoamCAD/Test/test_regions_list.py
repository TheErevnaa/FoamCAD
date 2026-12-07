# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6-02 / A6-09: the Named Regions list is a selection surface with in-place rename.

The list's decisions are pure helpers in `Gui/panel.py` and are held here under plain CPython
(FoamApp/FoamGui stubbed): which faces a row stands for, which rows own a pick, which facade
operation a cell edit sends, how a multi-row merge is formed. The live half (row click selects
faces, a pick selects the row, F2 edits the cell, the context menu) is
`Test/regions_list_gui_check.py`, run through `Distribution/gui_evidence.py`.
"""

from __future__ import annotations

import ast
import io
import sys
import tokenize
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

with _STUBS:
    from Gui import panel  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_WALL = {"sem_id": "surfreg_1", "kind": "surface", "display_name": "Wall", "export_name": "wall",
         "role": "wall", "members": ["Doc#Box.Face1", "Doc#Box.Face2"]}
_WALL2 = {"sem_id": "surfreg_2", "kind": "surface", "display_name": "Wall 2", "export_name": "wall_2",
          "role": "wall", "members": ["Doc#Box.Face3"]}
_INLET = {"sem_id": "surfreg_3", "kind": "surface", "display_name": "Inlet", "export_name": "inlet",
          "role": "inlet", "members": ["Box.Face4"]}
_UNASSIGNED = {"sem_id": "", "display_name": "Box.Face6", "role": "unassigned face", "members": ()}


class RowFaces(unittest.TestCase):
    def test_members_lose_their_document_prefix(self):
        self.assertEqual(panel.region_refs(_WALL), ("Box.Face1", "Box.Face2"))
        self.assertEqual(panel.region_refs(_INLET), ("Box.Face4",))

    def test_an_unassigned_row_stands_for_its_face(self):
        self.assertEqual(panel.region_refs(_UNASSIGNED), ("Box.Face6",))

    def test_a_pick_selects_every_row_that_owns_it(self):
        rows = [_WALL, _WALL2, _INLET]
        self.assertEqual(panel.rows_owning(rows, ["Box.Face2"]), [0])
        self.assertEqual(panel.rows_owning(rows, ["Box.Face3", "Box.Face4"]), [1, 2])
        self.assertEqual(panel.rows_owning(rows, ["Box.Face9"]), [])
        self.assertEqual(panel.rows_owning(rows, []), [])


class InPlaceRename(unittest.TestCase):
    def test_display_name_cell_renames_the_display_name(self):
        self.assertEqual(panel.rename_request(panel.DISPLAY_COLUMN, "surfreg_1", "Wall", " Hull "),
                         ("SEM.RENAME.DISPLAY", {"region": "surfreg_1", "name": "Hull"}))

    def test_export_name_cell_renames_the_export_name(self):
        self.assertEqual(panel.rename_request(panel.EXPORT_COLUMN, "surfreg_1", "wall", "hull"),
                         ("SEM.RENAME.EXPORT", {"region": "surfreg_1", "name": "hull"}))

    def test_an_unchanged_or_empty_cell_sends_nothing(self):
        self.assertIsNone(panel.rename_request(panel.DISPLAY_COLUMN, "surfreg_1", "Wall", "Wall"))
        self.assertIsNone(panel.rename_request(panel.DISPLAY_COLUMN, "surfreg_1", "Wall", "  "))
        self.assertIsNone(panel.rename_request(panel.DISPLAY_COLUMN, "", "Box.Face6", "x"))
        self.assertIsNone(panel.rename_request(panel.ROLE_COLUMN, "surfreg_1", "wall", "inlet"))


class MergeSelectedRows(unittest.TestCase):
    def test_the_current_row_keeps_its_identity(self):
        self.assertEqual(panel.merge_request(_WALL2, [_WALL, _WALL2]),
                         ("SEM.SURFACE.MERGE", {"into": "surfreg_2", "regions": ["surfreg_1"]}))

    def test_roles_must_agree(self):
        with self.assertRaisesRegex(ValueError, "role"):
            panel.merge_request(_WALL, [_WALL, _INLET])

    def test_a_merge_needs_two_regions(self):
        with self.assertRaisesRegex(ValueError, "two"):
            panel.merge_request(_WALL, [_WALL])


def _code_only(text: str) -> str:
    kept = []
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type not in (tokenize.COMMENT, tokenize.STRING):
            kept.append(token.string)
    return " ".join(kept)


class NoModalChain(unittest.TestCase):
    """A6-09: the list's own actions (rename, classify, accept, reject, accept all) open no prompt."""

    def test_region_list_code_opens_no_input_dialog(self):
        source = (Path(panel.__file__)).read_text(encoding="utf-8")
        start = source.index("def show_named_regions_panel")
        end = source.index("# The parametric feature browser")
        code = _code_only(source[start:end])
        self.assertNotIn("QInputDialog", code)
        self.assertNotIn("NoEditTriggers", code)
        self.assertNotIn("SingleSelection", code)


class RibbonActionsUseTheList(unittest.TestCase):
    """A6-09: Rename Export Name and Merge Regions from the ribbon open the list; no dialog chain."""

    def test_one_picked_region_opens_its_export_cell(self):
        self.assertEqual(panel.region_action_step("rename_export", 1), "edit")
        self.assertEqual(panel.region_action_step("rename_export", 0), "hint")
        self.assertEqual(panel.region_action_step("merge", 3), "hint")
        self.assertTrue(set(panel.REGION_ACTION_HINTS) == {"rename_export", "merge"})

    def test_a_merge_that_retires_a_published_name_says_so(self):
        published = dict(_WALL2, published=True)
        self.assertIn("'wall_2'", panel.merge_warning(_WALL, [_WALL, published]))
        self.assertEqual(panel.merge_warning(_WALL, [_WALL, _WALL2]), "")
        self.assertEqual(panel.merge_warning(published, [published, _WALL]), "")

    def test_the_commands_have_no_dialog_chain(self):
        import ast

        tree = ast.parse((Path(panel.__file__).parent / "commands_regions.py").read_text(encoding="utf-8"))
        classes = {node.name: ast.unparse(node) for node in tree.body if isinstance(node, ast.ClassDef)}
        for name, action in (("RenameExport", "rename_export"), ("MergeRegions", "merge")):
            with self.subTest(command=name):
                source = classes[name]
                for banned in ("QInputDialog", "pick_region", "pick_regions", "confirm_merge"):
                    self.assertNotIn(banned, source)
                self.assertIn("start_region_action('%s')" % action, source)


class _Artifact:
    def __init__(self, kind, payload):
        self.kind, self.payload = kind, payload


class _Outcome:
    def __init__(self, succeeded, message="", artifacts=()):
        self.succeeded, self.message, self.status, self.artifacts = succeeded, message, "", artifacts


class ListEdits(unittest.TestCase):
    """A6-08: delete, remove faces, colour and one-region-per-face run the 1FG region ops from the list."""

    def test_one_region_per_face(self):
        self.assertEqual(panel.faces_as_regions(["Box.Face1", " Box.Face2", "Box.Face1", ""]),
                         [{"name": "Box Face1", "members": ["Box.Face1"]},
                          {"name": "Box Face2", "members": ["Box.Face2"]}])

    def test_status_lines(self):
        refused = _Outcome(False, "region 'Inlet' is referenced by interface 'I1'")
        self.assertEqual(panel.region_edit_message("SEM.REGION.DELETE", refused),
                         "Delete refused: region 'Inlet' is referenced by interface 'I1'")
        deleted = _Outcome(True, artifacts=(_Artifact("semantic_regions_deleted",
                                                      {"deleted": ["surfreg_1"], "released_faces": ["d#B.Face1", "d#B.Face2"]}),))
        self.assertEqual(panel.region_edit_message("SEM.REGION.DELETE", deleted),
                         "deleted 1 region(s); 2 face(s) are unassigned again")
        removed = _Outcome(True, artifacts=(_Artifact("semantic_members_removed",
                                                      {"region": "surfreg_1", "removed": ["B.Face1"], "remaining": 3}),))
        self.assertEqual(panel.region_edit_message("SEM.SURFACE.REMOVE_MEMBER", removed), "removed 1 face(s); 3 remain")
        created = _Outcome(True, artifacts=(_Artifact("semantic_regions_created", {"created": ["a", "b"]}),))
        self.assertEqual(panel.region_edit_message("SEM.SURFACE.CREATE.BATCH", created), "created 2 region(s) in one step")
        cleared = _Outcome(True, artifacts=(_Artifact("semantic_region_color", {"regions": ["a"], "color": None}),))
        self.assertEqual(panel.region_edit_message("SEM.REGION.SET_COLOR", cleared), "colour cleared")
        self.assertEqual(panel.region_edit_message("SEM.REGION.SET_COLOR", None), "")

    def test_each_edit_invokes_its_op_with_then(self):
        tree = ast.parse(Path(panel.__file__).read_text(encoding="utf-8"))
        bodies = {n.name: ast.unparse(n) for n in tree.body if isinstance(n, ast.FunctionDef)}
        for function, op in (("_delete_regions", "SEM.REGION.DELETE"),
                             ("_remove_members", "SEM.SURFACE.REMOVE_MEMBER"),
                             ("_region_per_face", "SEM.SURFACE.CREATE.BATCH"),
                             ("_set_color", "SEM.REGION.SET_COLOR")):
            self.assertIn("invoke('%s', then=_edit_done(" % op, bodies[function])
        self.assertIn("dialog.open()", bodies["_pick_color"])
        self.assertNotIn(".exec", bodies["_pick_color"])
        self.assertIn("Delete anyway", bodies["_row_menu"])


class NoRebuildUnderAnOpenEditor(unittest.TestCase):
    """BUG-2430 (and Generate Variant): a refresh or row sync that arrives while a cell editor is open waits
    for the editor to close, then runs once. Guard added for the suspected cause; to be confirmed live."""

    def setUp(self):
        self.editing = [False]
        self.ran = []
        self.guard = panel.RefreshWhileEditing(lambda: self.editing[0])

    def test_no_editor_runs_at_once(self):
        self.assertTrue(self.guard.run("refresh", lambda: self.ran.append("refresh")))
        self.assertEqual(self.ran, ["refresh"])
        self.assertEqual((self.guard.deferred, self.guard.delivered), (0, 0))

    def test_an_open_editor_defers_and_closing_delivers_once(self):
        self.editing[0] = True
        self.assertFalse(self.guard.run("refresh", lambda: self.ran.append("first")))
        self.assertFalse(self.guard.run("refresh", lambda: self.ran.append("latest")))
        self.assertFalse(self.guard.run("rows", lambda: self.ran.append("rows")))
        self.assertEqual(self.ran, [], "nothing rebuilt under the editor")
        self.assertEqual(self.guard.editor_closed(), 0, "still editing: nothing delivered")
        self.editing[0] = False
        self.assertEqual(self.guard.editor_closed(), 2)
        self.assertEqual(self.ran, ["latest", "rows"], "the latest refresh per key, once")
        self.assertEqual(self.guard.editor_closed(), 0, "delivered once only")
        self.assertEqual((self.guard.deferred, self.guard.delivered), (3, 2))

    def test_the_panels_route_their_rebuilds_through_the_guard(self):
        root = Path(__file__).resolve().parents[1] / "Gui"
        source = (root / "panel.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        bodies = {n.name: ast.get_source_segment(source, n) for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.assertIn('_edit_guarded(dock, "refresh", lambda: _refresh_now(dock))', bodies["_refresh"])
        self.assertIn('_edit_guarded(dock, "rows", lambda: _select_owning_rows(dock))', bodies["_follow_view_picks"])
        self.assertIn("guard_table_edits(dock, list(tables.values()))", source)
        params = (root / "panel_param.py").read_text(encoding="utf-8")
        ptree = ast.parse(params)
        pbodies = {n.name: ast.get_source_segment(params, n) for n in ptree.body if isinstance(n, ast.FunctionDef)}
        self.assertIn('_edit_guarded(dock, "refresh", _refresh_now)', pbodies["refresh"])
        self.assertIn("guard_table_edits(dock, [table])", pbodies["show_parameters_panel"])


if __name__ == "__main__":
    unittest.main()
