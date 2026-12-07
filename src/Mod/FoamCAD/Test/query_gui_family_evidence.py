# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for the §15.9 query GUI (Gui/commands_query.py).

Run through the GUI evidence harness, which gives FoamCAD.exe a console its
GUI subsystem otherwise lacks:

    python Distribution/gui_evidence.py --script Test/query_gui_family_evidence.py

Four things are asserted here that no headless check can assert:

  * the ten `QUERY.*` commands are registered with FoamCAD and are active;
  * the Inspect dock builds and renders each of the ten read models;
  * `QUERY.CURRENT_SELECTION` -- a live session's selection (BUG-2825) -- is
    answered from a real 3D selection, which is the only place it *can* be
    answered;
  * asking every query mutates nothing: same objects, same states, same
    journal length before and after.

The last one is the reason this file exists rather than a unit test. A read
model's purity is provable on stubs; that the *GUI path* to it is pure is a
property of the running application.
"""

from __future__ import annotations

import FoamApp
import FoamGui
from PySide6 import QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def _dock(name):
    return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, name)


def _document_state(document, facade):
    """The fingerprint a query must not change."""
    return (
        sorted((o.Name, tuple(sorted(o.State or []))) for o in document.Objects),
        len(list(facade.journal)),
    )


def main():
    print("=" * 72)
    print("FoamCAD §15.9 query GUI evidence")
    print("=" * 72)
    check(bool(FoamApp.GuiUp), "a real GUI session is active")

    import Gui.commands as commands
    import Gui.commands_query as query_commands
    import Gui.panel_query as query_panel

    # -- the commands are registered and governed -------------------------

    registered = set(FoamGui.listCommands())
    expected = set(query_commands.COMMANDS)
    missing = sorted(expected - registered)
    check(not missing, f"all {len(expected)} query commands are registered ({missing})")

    # A toolbar entry naming a command that does not exist is an empty slot,
    # which reads as a broken build rather than a missing family.
    dangling = [n for n in query_commands.QUERY_TOOLBAR if n not in registered]
    check(not dangling, f"the query toolbar names only registered commands ({dangling})")

    workbench = FoamGui.getWorkbench("FoamCADModel")
    carried = tuple(getattr(workbench, "toolbar_commands", ()))
    absent = [n for n in query_commands.QUERY_TOOLBAR if n not in carried]
    check(
        not absent,
        f"the Model workspace carries the Inspect toolbar ({absent})",
    )

    document = FoamApp.newDocument("QueryEvidence")
    box = document.addObject("Part::Box", "QueryBox")
    box.Length, box.Width, box.Height = 20, 30, 40
    document.recompute()
    QtWidgets.QApplication.processEvents()

    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    check(registry is not None, "the capability registry is bound to the session")

    inactive = []
    undisclosed = []
    for name, cls in sorted(query_commands.COMMANDS.items()):
        instance = cls()
        if not instance.IsActive():
            inactive.append(name)
        resources = instance.GetResources()
        if not resources.get("MenuText") or not resources.get("ToolTip"):
            undisclosed.append(name)
    check(not inactive, f"every query command is active with a document ({inactive})")
    check(not undisclosed, f"every query command names itself ({undisclosed})")

    # §3.10: a limitation recorded in Artifact 1 and never shown is the same
    # failure as an undisclosed uncertified capability.
    if registry is not None:
        tip = query_commands.QueryCurrentSelection().GetResources()["ToolTip"]
        limitation = registry.get("QUERY.CURRENT_SELECTION").known_limitations
        check(
            bool(limitation) and limitation in tip,
            "QUERY.CURRENT_SELECTION discloses its matrix limitation verbatim",
        )
        check(
            "live GUI session" in tip and "headless" in tip,
            "QUERY.CURRENT_SELECTION says it reports a live GUI session",
        )

    facade = commands.session(document)
    before = _document_state(document, facade)

    # -- the dock builds and renders every read model ---------------------

    try:
        dock = query_panel.show_query_panel("QUERY.DOCUMENT_INVENTORY")
        check(dock is not None, "the Inspect dock opens")
        check(_dock(query_panel.DOCK_NAME) is not None, "the Inspect dock is a Qt dock")

        tree = dock.findChild(QtWidgets.QTreeWidget)
        check(tree is not None, "the Inspect dock owns a tree widget")

        selector = dock._foamcad_selector
        # QUERY.DOWNSTREAM_USAGE was removed on purpose (foamcad/facade/legacy_ops.py
        # REMOVED), so the registry, not a literal, is the count (BUG-1520).
        from foamcad.query import SPECS  # noqa: PLC0415
        check(
            selector.count() == len(SPECS) == 10,
            f"the query selector offers all {len(SPECS)} read models ({selector.count()})",
        )

        result = dock._foamcad_result
        check(
            result is not None and result.answered,
            "QUERY.DOCUMENT_INVENTORY is answered through the panel",
        )
        if result is not None and result.answered:
            check(
                result.payload["counts"]["objects"] >= 1,
                "the inventory reports the document's objects",
            )
            check(
                tree.topLevelItemCount() > 0,
                f"the answer is rendered as rows ({tree.topLevelItemCount()})",
            )
            header = dock._foamcad_header.toolTip()
            check("ANSWERED" in header, "the header tooltip states the status")
            check(
                (result.provenance.revision or "") in header,
                "the header tooltip states which revision was read",
            )

        # Every one of the ten, driven through the selector exactly as a
        # user would. A refusal is a legitimate outcome for the two that need
        # parameters; what must never happen is a crash or a silent blank.
        answered, refused, guided, failed = [], [], [], []
        for index in range(selector.count()):
            query_id = selector.itemData(index)
            selector.setCurrentIndex(index)
            QtWidgets.QApplication.processEvents()
            outcome = dock._foamcad_result
            if outcome is None:
                if (query_id == "QUERY.GEOMETRY_PROPERTIES"
                        and "Select one body, face or edge" in dock._foamcad_header.text()
                        and tree.topLevelItemCount() == 0):
                    guided.append(query_id)
                else:
                    failed.append(query_id)
            elif outcome.answered:
                answered.append(query_id)
            elif outcome.refused:
                refused.append(query_id)
            else:
                failed.append(query_id)
        check(not failed, f"no read model fails through the panel ({failed})")
        print(f"{INFO} answered: {len(answered)}, refused: {len(refused)} {refused}, "
              f"guided: {len(guided)} {guided}")

        # An unset target is a guided empty state, not a backend refusal.
        selector.setCurrentIndex(selector.findData("QUERY.GEOMETRY_PROPERTIES"))
        dock._foamcad_fields["target"][1].setText("")
        outcome = query_panel.refresh_query_panel(dock)
        check(
            outcome is None and dock._foamcad_result is None,
            "a missing target does not issue a backend query or guess a target",
        )
        check("Select one body, face or edge" in dock._foamcad_header.text(),
              "the empty state guides the user to select geometry")
        check(tree.topLevelItemCount() == 0,
              "the empty state renders no rows, so it cannot read as 'nothing found'")

        # -- the selection, from a real 3D pick --------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(document.Name, box.Name, "Face1")
        FoamGui.Selection.addSelection(document.Name, box.Name, "Face3")
        QtWidgets.QApplication.processEvents()

        targets = query_commands.selection_targets()
        check(
            targets == ["QueryBox.Face1", "QueryBox.Face3"],
            f"every picked face becomes its own reference ({targets})",
        )

        selector.setCurrentIndex(selector.findData("QUERY.CURRENT_SELECTION"))
        QtWidgets.QApplication.processEvents()
        outcome = dock._foamcad_result
        check(
            outcome is not None and outcome.answered,
            "QUERY.CURRENT_SELECTION is answered from the live GUI session",
        )
        if outcome is not None and outcome.answered:
            counts = outcome.payload["counts"]
            check(
                counts["entries"] == 2 and counts["faces"] == 2,
                f"both picked faces reach the read model ({counts})",
            )
            check(
                counts["unresolved"] == 0,
                "the picked faces resolve against the document",
            )
            check(
                "no headless equivalent" in dock._foamcad_header.text(),
                "the panel says this answer has no headless equivalent",
            )

        # -- geometry properties, targeted from that same selection ------
        selector.setCurrentIndex(selector.findData("QUERY.GEOMETRY_PROPERTIES"))
        query_panel._fill_from_selection(dock)
        check(
            dock._foamcad_fields["target"][1].text() == "QueryBox.Face1",
            "the target field fills from the 3D selection",
        )
        outcome = query_panel.refresh_query_panel(dock)
        check(
            outcome is not None and outcome.answered,
            "QUERY.GEOMETRY_PROPERTIES measures the picked face",
        )
        if outcome is not None and outcome.answered:
            face = outcome.payload.get("face") or {}
            check(
                abs(float(face.get("area_mm2", 0.0)) - 30 * 40) < 1e-6,
                f"the face area is the read model's, not the panel's "
                f"({face.get('area_mm2')} == 30*40 = 1200)",
            )

        # -- the whole envelope survives a round trip to the clipboard ---
        query_panel._copy_json(dock)
        pasted = QtWidgets.QApplication.clipboard().text()
        check(
            '"provenance"' in pasted and '"query_id"' in pasted,
            "Copy JSON copies the envelope, not a bare payload",
        )
    except Exception as exc:  # noqa: BLE001
        check(False, f"the Inspect dock drives without exception: {exc}")
        import traceback

        traceback.print_exc()

    # -- nothing moved ----------------------------------------------------

    after = _document_state(document, facade)
    check(before[0] == after[0], "asking every query changed no object or its state")
    check(
        before[1] == after[1],
        f"asking every query wrote nothing to the journal ({before[1]} -> {after[1]})",
    )

    dock = _dock(query_panel.DOCK_NAME)
    if dock is not None:
        dock.close()
        dock.deleteLater()
    FoamGui.Selection.clearSelection()
    FoamApp.closeDocument(document.Name)

    print("=" * 72)
    if _failures:
        print(f"QUERY GUI CHECK: FAILED ({len(_failures)})")
        return 1
    print("QUERY GUI CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
