# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for the document GUI family (DOC.*, plus four stragglers).

Eleven capability-matrix rows declared `gui=required` and had no command at
all. This proves, in a real Qt session, that they have one now -- and that the
commands do the thing the rows promise rather than merely appearing in a dict.

What is driven here, and why each one is driven rather than asserted:

  * **Registration.** A command in `COMMANDS` that FoamCAD never registered is
    not a button. `FoamGui.listCommands()` is the only authority on that.
  * **A real import of a real corpus file.** `corpus/import/{stl,iges,brep}`
    carry the same 60x50x40 box in three formats, so the report can be checked
    against a known part. The STL and IGES cases are the point: the matrix
    records that one is tessellation-only and the other frequently produces
    open shells, and this asserts the user is told.
  * **A real DRY_RUN.** The defeature panel's Preview claims nothing is
    changed. That claim is worth exactly as much as a count of the document's
    objects before and after it, so that is what is taken.
  * **A real commit after that preview.** A preview that cannot be followed by
    the operation it previewed is a demo.

Run:  python Distribution/gui_evidence.py --script Test/document_gui_family_evidence.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp
import FoamGui
from PySide6 import QtWidgets

from _evidence import find_corpus
from job_wait import resolve as _settled  # BUG-2421: a routed command's result, once it ended

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def _dock(name):
    return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, name)


def _close_dock(name):
    dock = _dock(name)
    if dock is not None:
        dock.close()
        dock.deleteLater()


def _select(document, obj):
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(document.Name, obj.Name)


# ---------------------------------------------------------------- sections


def section_registration(documents):
    """Every command in the family is a registered FoamCAD command."""
    registered = set(FoamGui.listCommands())
    missing = sorted(set(documents.COMMANDS) - registered)
    check(
        not missing,
        f"all {len(documents.COMMANDS)} document-family commands are registered "
        f"({missing or 'none missing'})",
    )
    check(
        all(name in documents.COMMANDS for name in documents.DOCUMENT_TOOLBAR),
        "the document toolbar lists only commands that exist",
    )

    # A command in a dict is not a button. The workspaces are asked what they
    # would build a toolbar from, which is the tuple InitGui actually uses.
    for workbench_name, expected in (
        ("FoamCADModel", documents.MODEL_DOCUMENT_TOOLBAR),
        ("FoamCADPrepare", documents.PREPARE_DOCUMENT_TOOLBAR),
    ):
        workbench = FoamGui.listWorkbenches().get(workbench_name)
        if not check(workbench is not None, f"{workbench_name} is registered"):
            continue
        toolbar = tuple(workbench.toolbar_commands)
        missing = [name for name in expected if name not in toolbar]
        check(
            not missing,
            f"{workbench_name} carries this family's tools "
            f"({missing or 'all present'})",
        )

    # 3.10: availability comes from the matrix, and the matrix is loaded.
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    if check(registry is not None, "the capability registry is loaded in this session"):
        rows = [
            registry.get(cls.operation_id)
            for cls in documents.COMMANDS.values()
            if cls.operation_id in registry
        ]
        check(
            len(rows) == len(documents.COMMANDS),
            "every command's operation has a matrix row",
        )
        check(
            all(row.is_available_in_gui for row in rows),
            "every row this family exposes declares GUI availability",
        )


def section_new_project_is_reachable_with_no_document(documents):
    """DOC.CREATE must be offerable before a document exists."""
    previous = FoamApp.ActiveDocument
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    active = documents.COMMANDS["FoamCAD_DocCreate"]().IsActive()
    check(active, "New Project is active with no document open")
    if previous is not None:  # pragma: no cover - defensive
        FoamApp.setActiveDocument(previous.Name)

    # And the neighbouring commands are not, because they need a document.
    inactive = documents.COMMANDS["FoamCAD_RevisionCreate"]().IsActive()
    check(not inactive, "Mark Revision is inactive with no document open")


def section_tooltips_disclose(documents):
    """The matrix's `known_limitations` reaches the tooltip, verbatim."""
    registry = getattr(FoamApp, "__foamcad_capabilities__", None)
    if registry is None:
        check(False, "capability registry available for tooltip disclosure")
        return
    for name in ("FoamCAD_ImportIges", "FoamCAD_ImportStl", "FoamCAD_ImportBrep"):
        command = documents.COMMANDS[name]()
        limitation = registry.get(command.operation_id).known_limitations
        tip = command.GetResources()["ToolTip"]
        check(
            limitation in tip,
            f"{name} tooltip quotes its recorded limitation ({limitation!r})",
        )


def section_import(documents, panels):
    """Import real corpus geometry and read the report the user would read."""
    corpus = find_corpus("import")
    if corpus is None:
        print(f"{INFO} corpus/import not found; import section skipped")
        return

    document = FoamApp.newDocument("DocGuiImport")
    FoamApp.setActiveDocument(document.Name)

    for operation, sub, filename in (
        ("DOC.IMPORT.STL", "stl", "box.stl"),
        ("DOC.IMPORT.IGES", "iges", "box.iges"),
        ("DOC.IMPORT.BREP", "brep", "box.brep"),
    ):
        case = corpus / sub / "box_60x50x40" / "input" / filename
        if not case.is_file():
            check(False, "%s: the model file is there: %s is missing, nothing was measured (BUG-4452)" % (operation, case))
            continue

        result = _settled(documents.invoke(operation, path=str(case)))
        if not check(result is not None and result.succeeded,
                     f"{operation} imported {filename}"):
            continue

        text = panels.import_report_text(operation, str(case), result)
        registry = getattr(FoamApp, "__foamcad_capabilities__", None)
        if registry is not None:
            limitation = registry.get(operation).known_limitations
            if limitation:
                check(
                    limitation in text,
                    f"{operation} report states its recorded limitation",
                )
        check(
            "Units:" in text,
            f"{operation} report says where the units came from",
        )

        payload = documents.artifact(result, "import_report")
        inventory = payload.get("inventory", [])
        check(bool(inventory), f"{operation} report carries an inventory")
        if inventory:
            classification = inventory[0]["classification"]
            check(
                classification in text,
                f"{operation} report names what arrived: {classification}",
            )
            if operation == "DOC.IMPORT.STL":
                # 8.1: STL is tessellation. If this ever reports a solid, the
                # user has been handed exact geometry that does not exist.
                check(
                    inventory[0]["solids"] == 0,
                    f"STL import is not a solid (solids={inventory[0]['solids']}, "
                    f"classification={classification})",
                )
                check(
                    any("tessellat" in w.lower() for w in result.warnings),
                    "STL import warns that it is tessellated, not exact",
                )

        # The panel itself, in Qt, rendering the same text.
        panels.show_import_report(operation, str(case), result)
        dock = _dock("FoamCADImportReport")
        if check(dock is not None, f"{operation} opens the Import Report dock"):
            view = dock.findChild(QtWidgets.QTextEdit)
            check(
                view is not None and "Units:" in view.toPlainText(),
                f"{operation} report is visible in the dock",
            )

    _close_dock("FoamCADImportReport")
    FoamApp.closeDocument(document.Name)


def section_revision_compare(documents, panels):
    """DOC.REVISION.COMPARE renders a diff, not a dump."""
    from foamcad.facade import Quantity

    document = FoamApp.newDocument("DocGuiRevision")
    FoamApp.setActiveDocument(document.Name)

    # Each step settles before the next: the comparison must see the box.
    _settled(documents.invoke("DOC.CREATE", name=document.Label))  # BUG-2969: records the document, never renames it
    _settled(documents.invoke("DOC.REVISION.CREATE", label="baseline"))
    _settled(documents.invoke(
        "CAD.PRIMITIVE.CREATE",
        kind="box",
        length=Quantity(60.0, "mm"),
        width=Quantity(50.0, "mm"),
        height=Quantity(40.0, "mm"),
    ))

    panels.show_revision_compare_panel()
    dock = _dock("FoamCADRevisionCompare")
    if not check(dock is not None, "the Revision Comparison dock is created"):
        FoamApp.closeDocument(document.Name)
        return

    combos = dock.findChildren(QtWidgets.QComboBox)
    check(len(combos) >= 2, "the panel offers both sides of the comparison")
    check(
        combos[0].count() >= 2,
        f"the revision picker lists this document's revisions ({combos[0].count()})",
    )
    check(
        "Mark Revision: baseline" in " ".join(  # M7 D-B027-2: the step's words, not its operation id
            combos[0].itemText(i) for i in range(combos[0].count())
        ),
        "revisions are labelled with the step that produced them",
    )

    payload = panels._compare_revisions(dock)
    if check(payload is not None, "the comparison reached the read model"):
        check(
            not payload["identical_revision"],
            "the default comparison is between two different revisions",
        )
        tree = dock.findChild(QtWidgets.QTreeWidget)
        check(
            tree is not None and tree.topLevelItemCount() >= 5,
            f"the diff renders its sections "
            f"({tree.topLevelItemCount() if tree else 0})",
        )
        sections = dict(panels.diff_rows(payload))
        added = payload["body_inventory"]["added"]
        check(
            bool(added),
            f"the diff shows the body the last operation added ({sorted(added)})",
        )
        check(
            any(key.startswith("Bodies") for key in sections),
            "the diff has a Bodies section",
        )

    _close_dock("FoamCADRevisionCompare")
    FoamApp.closeDocument(document.Name)


def section_assembly_and_sketch(documents, panels):
    """CAD.ASSEMBLY.PLACE and CAD.SKETCH.CONSTRAIN, driven through their panels."""
    from foamcad.facade import Quantity

    document = FoamApp.newDocument("DocGuiPlace")
    FoamApp.setActiveDocument(document.Name)

    result = _settled(documents.invoke(
        "CAD.PRIMITIVE.CREATE",
        kind="box",
        length=Quantity(10.0, "mm"),
        width=Quantity(10.0, "mm"),
        height=Quantity(10.0, "mm"),
    ))
    component = document.getObject(result.created[0].identifier)

    panels.show_assembly_place_panel()
    dock = _dock("FoamCADAssemblyPlace")
    if check(dock is not None, "the Place Component dock is created"):
        units = [c for c in dock.findChildren(QtWidgets.QComboBox)]
        check(
            len(units) >= 3,
            "the placement panel offers length units, angle units and an axis",
        )
        check(
            "mm" in [units[0].itemText(i) for i in range(units[0].count())]
            and "in" in [units[0].itemText(i) for i in range(units[0].count())],
            "position units are chosen, not assumed",
        )

        _select(document, component)
        # The panel loads the picked component's current anchor position on
        # the next event-loop turn (_sync_place_panel); let it land before
        # typing, as it does before a person can type.
        QtWidgets.QApplication.processEvents()
        # 25.4 mm to the inch, and this file does not know that -- the unit
        # string rides in a Quantity and foamcad.cad.units resolves it.
        dock._foamcad_length_unit.setCurrentText("in")
        dock._foamcad_position["x"].setValue(1.0)
        dock._foamcad_rotation.setValue(90.0)
        planned = panels._preview_place_component(dock)
        if planned is not None and planned.status.value == "RUNNING":  # BUG-2583: the preview lane answers later
            from job_wait import _pump_until
            arrived = []
            dock._foamcad_preview_done = arrived.append
            _pump_until(lambda: bool(arrived) and dock._foamcad_previewed is not None
                        and not dock._foamcad_preview_timer.isActive(), 90.0)
            planned = arrived[-1] if arrived else planned
        check(planned is not None and planned.status.value == "PLANNED",
              "the placement panel previews before Done")
        placed = _settled(panels._place_component(dock))
        check(
            placed is not None and placed.succeeded,
            "the placement panel reached CAD.ASSEMBLY.PLACE",
        )
        check(
            abs(component.Placement.Base.x - 25.4) < 1e-6,
            f"one inch was placed as 25.4 mm (got {component.Placement.Base.x})",
        )
        check(
            abs(component.Placement.Rotation.Angle - 1.5707963267948966) < 1e-6,
            f"90 deg became a quarter turn "
            f"(got {component.Placement.Rotation.Angle} rad)",
        )
    _close_dock("FoamCADAssemblyPlace")

    panels.show_sketch_constrain_panel()
    dock = _dock("FoamCADSketchConstrain")
    if check(dock is not None, "the Constrained Sketch dock is created"):
        dock._foamcad_fields["width"].setValue(30.0)
        dock._foamcad_fields["height"].setValue(20.0)
        sketch_result = _settled(panels._create_constrained_sketch(dock))
        check(
            sketch_result is not None and sketch_result.succeeded,
            "the sketch panel reached CAD.SKETCH.CONSTRAIN",
        )
        if sketch_result is not None and sketch_result.created:
            sketch = document.getObject(sketch_result.created[0].identifier)
            constrained = bool(sketch.FullyConstrained)
            status = dock._foamcad_status.text()
            # 6.2 makes constraint status meaningful, and 3.10 makes the
            # *reported* status the thing that must be true. The panel is
            # asserted against reality rather than against the happy case:
            # `create_rectangle_sketch` adds coincidence and horizontal/vertical
            # constraints but no dimensions and no anchor, so the profile it
            # builds is NOT fully constrained today despite its docstring. That
            # is a handler defect, not a panel one -- and a panel that claimed
            # otherwise would be the defect this check exists to catch.
            if constrained:
                check(
                    "fully constrained" in status,
                    f"the panel reports a fully-constrained profile as such "
                    f"({status!r})",
                )
            else:
                check(
                    bool(sketch_result.warnings)
                    and "not fully constrained" in status,
                    f"the panel repeats the handler's under-constrained warning "
                    f"rather than implying the profile is fixed ({status!r})",
                )
            print(
                f"{INFO} CAD.SKETCH.CONSTRAIN produced a profile with "
                f"FullyConstrained={constrained}; warnings={sketch_result.warnings}"
            )
    _close_dock("FoamCADSketchConstrain")

    FoamApp.closeDocument(document.Name)


def section_orient_fix(documents):
    """PREP.ORIENT_FIX previews as a structural change with zero deviation."""
    import Part
    from foamcad.facade import LifecycleState

    document = FoamApp.newDocument("DocGuiOrient")
    FoamApp.setActiveDocument(document.Name)
    # BUG-254 (as BUG-238): ORIENT_FIX refuses a correctly oriented box as
    # "nothing to change", so it gets an inward-oriented box to fix.
    inverted = document.addObject("Part::Feature", "InvertedBox")
    reversed_shape = Part.makeBox(20.0, 20.0, 20.0)
    reversed_shape.reverse()
    inverted.Shape = reversed_shape
    document.recompute()
    check(inverted.Shape.Volume < 0.0,
          f"the fixture box is inward-oriented (volume {inverted.Shape.Volume:.1f})")
    target = inverted.Name

    objects_before = len(document.Objects)
    plan = documents.preview("PREP.ORIENT_FIX", target=target)
    if check(plan is not None and plan.status is LifecycleState.PLANNED,
             "PREP.ORIENT_FIX produces a plan"):
        check(
            len(document.Objects) == objects_before,
            f"the orientation preview changed nothing "
            f"({objects_before} -> {len(document.Objects)} objects)",
        )
        record = documents.artifact(plan, "operation_record")
        check(bool(record), "the plan carries a 9.3 operation record")
        check(
            record.get("max_deviation_mm") == 0.0,
            f"orientation is structural: deviation "
            f"{record.get('max_deviation_mm')} mm, not a material change",
        )
        text = documents.describe_operation_record(record)
        check(
            "PREP.ORIENT_FIX" in text and "deviation" in text,
            "the confirmation text is built from the record, not narrated",
        )

    applied = _settled(documents.invoke("PREP.ORIENT_FIX", target=target))
    check(
        applied is not None and applied.succeeded,
        "PREP.ORIENT_FIX commits after its preview",
    )
    FoamApp.closeDocument(document.Name)


def section_defeature_rule(documents, panels):
    """PREP.DEFEATURE.RULE previews per rule, changes nothing, then commits."""
    from foamcad.facade import Quantity

    document = FoamApp.newDocument("DocGuiDefeature")
    FoamApp.setActiveDocument(document.Name)
    box = _settled(documents.invoke(
        "CAD.PRIMITIVE.CREATE",
        kind="box",
        length=Quantity(60.0, "mm"),
        width=Quantity(50.0, "mm"),
        height=Quantity(40.0, "mm"),
    ))
    drilled = _settled(documents.invoke(
        "CAD.HOLE",
        base=box.created[0].identifier,
        diameter=Quantity(4.0, "mm"),
        # Centred: the default position is the box corner, which cuts a
        # quarter-round notch, not a hole; since IB-03 a partial cylinder is
        # a round and the hole rule rightly leaves it alone.
        position=(Quantity(30.0, "mm"), Quantity(25.0, "mm"), Quantity(0.0, "mm")),
    ))
    if not check(drilled is not None and drilled.succeeded,
                 "a drilled fixture is available to defeature"):
        FoamApp.closeDocument(document.Name)
        return
    target = document.getObject(drilled.created[0].identifier)

    panels.show_defeature_rule_panel()
    dock = _dock("FoamCADDefeatureRule")
    if not check(dock is not None, "the Defeature by Rule dock is created"):
        FoamApp.closeDocument(document.Name)
        return

    check(
        not dock._foamcad_apply.isEnabled(),
        "Apply is disabled before a preview has run (3.8)",
    )

    labels = " ".join(l.text() for l in dock.findChildren(QtWidgets.QLabel))
    check("DELETES" in labels, "the panel says, in words, that Apply deletes")
    # Parity wave D (eca42012fc) added per-feature exclusion: the panel lists
    # the features found and an unticked one is kept.
    check(
        "untick to keep one" in labels  # PLAN-034 E0: the note on screen is the short one
        and dock.findChild(QtWidgets.QListWidget, "FoamCADDefeatureCandidates") is not None,
        "the panel offers per-feature exclusion: a feature list where an unticked "
        "feature is kept",
    )

    _select(document, target)
    dock._foamcad_holes_on.setChecked(True)
    dock._foamcad_hole_diameter.setValue(6.0)
    dock._foamcad_area_on.setChecked(True)
    dock._foamcad_face_area.setValue(0.001)

    objects_before = len(document.Objects)
    plan_result = panels._preview_defeature(dock)
    if plan_result is not None and plan_result.status.value == "RUNNING":  # BUG-4777: the preview lane answers later
        from job_wait import _pump_until
        arrived = []
        dock._foamcad_preview_done = arrived.append
        _pump_until(lambda: bool(arrived), 90.0)
        plan_result = arrived[-1] if arrived else plan_result
    if check(plan_result is not None, "the preview reached the Facade"):
        check(
            len(document.Objects) == objects_before,
            f"the preview is a DRY_RUN and changed nothing "
            f"({objects_before} -> {len(document.Objects)} objects)",
        )
        plan = documents.artifact(plan_result, "defeature_plan")
        check(bool(plan.get("rules")), "the plan names its rules")
        check(
            len(plan.get("rules", [])) == 2,
            f"both enabled rules are reported, including any that matched "
            f"nothing ({len(plan.get('rules', []))} rows)",
        )
        table = dock.findChild(QtWidgets.QTableWidget)
        check(
            table is not None and table.rowCount() == len(plan.get("rules", [])),
            "the panel renders one row per rule (10.3)",
        )
        if table is not None and table.rowCount():
            names = [table.item(r, 0).text() for r in range(table.rowCount())]
            check(
                "hole_diameter_below_threshold" in names,
                f"each rule is named in the table ({names})",
            )
        check(
            dock._foamcad_apply.isEnabled(),
            "Apply becomes available once a plan has been shown",
        )
        check(
            "Nothing has been changed" in dock._foamcad_status.text(),
            f"the panel says the preview changed nothing "
            f"({dock._foamcad_status.text()!r})",
        )

    if dock._foamcad_apply.isEnabled():
        applied = _settled(panels._apply_defeature(dock))
        check(applied is not None, "Apply reached the Facade")
        if applied is not None and (applied.succeeded or applied.needs_review):
            record = documents.artifact(applied, "operation_record")
            check(
                bool(record.get("deleted")),
                f"the commit records which faces it removed "
                f"({record.get('deleted')})",
            )
            check(
                len(document.Objects) > objects_before,
                "the commit produced the defeatured body",
            )
        else:
            # 10.3: a refusal must still explain, per rule. That is evidence
            # too, so it is checked rather than treated as a failed section.
            message = applied.message if applied is not None else ""
            check(
                "Rules matched" in message,
                f"a refused batch still explains itself per rule ({message!r})",
            )
        check(
            not dock._foamcad_apply.isEnabled(),
            "Apply disarms itself; the next apply needs its own preview",
        )

    _close_dock("FoamCADDefeatureRule")
    FoamApp.closeDocument(document.Name)


def main():
    print("=" * 72)
    print("FoamCAD document GUI family evidence")
    print("=" * 72)
    check(bool(FoamApp.GuiUp), "a real GUI session is active")
    check(
        isinstance(FoamGui.getMainWindow(), QtWidgets.QMainWindow),
        "the FoamCAD main window is available",
    )

    from Gui import commands_document as documents
    from Gui import panel_document as panels

    for label, section, args in (
        ("registration", section_registration, (documents,)),
        ("new project", section_new_project_is_reachable_with_no_document, (documents,)),
        ("tooltips", section_tooltips_disclose, (documents,)),
        ("import", section_import, (documents, panels)),
        ("revision compare", section_revision_compare, (documents, panels)),
        ("assembly + sketch", section_assembly_and_sketch, (documents, panels)),
        ("orient fix", section_orient_fix, (documents,)),
        ("defeature rule", section_defeature_rule, (documents, panels)),
    ):
        print(f"\n--- {label} ---")
        try:
            section(*args)
        except Exception as exc:  # noqa: BLE001
            # A section that aborts is a failure of that section. It must not
            # take the remaining sections with it and read as fewer checks
            # rather than as a break.
            import traceback

            traceback.print_exc(limit=12)
            check(False, f"{label} section ran without exception: {exc}")

    print("=" * 72)
    if _failures:
        print(f"DOCUMENT GUI FAMILY: FAILED ({len(_failures)})")
        for item in _failures:
            print(f"  - {item}")
        return 1
    print("DOCUMENT GUI FAMILY: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
