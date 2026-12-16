# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for the Parameters workspace GUI (§5.5, FC8).

Run through the GUI evidence driver, which gives FoamCAD.exe the console its
GUI subsystem otherwise lacks:

    python Distribution/gui_evidence.py --script Test/param_gui_family_evidence.py

Not named `*_check.py` on purpose: `Distribution/run_checks.py` globs that
pattern and runs the result headlessly, where every assertion below would
report on the runner rather than on the product.

What this proves that `Test/test_param_gui.py` cannot:

  * the ten `PARAM.*` commands are registered with **FoamGui**, not merely
    present in a dict -- `discover_family_commands` has to find the module, the
    module has to import inside FoamCAD, and `GetResources`/`IsActive` have to
    survive a real capability registry;
  * the panel builds a real Qt dock and renders parameters the Facade returned;
  * the dialogs assemble and their readers produce the payloads the handlers
    accept -- built without entering a modal loop, which is why
    `panel_param.build_*_dialog` are separate from the functions that show them;
  * the §14.4 refusal reaches a modal dialog carrying the Facade's own words,
    driven by a genuinely refused `PARAM.BIND.DIRECT_EDIT`;
  * §3.8's before/after measurement is real: a design point moves a box and the
    reported volume delta matches the closed form on the box's own dimensions;
  * TI-F-018: Set and Generate Variant are one panel flow -- a value typed into
    the table is disclosed in the panel and applied from it, with no modal box.

The volumes below are closed-form on the fixture's dimensions, never read back
from the operation being certified.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

from job_wait import _pump_until, wait_idle
from job_wait import resolve as _settled  # BUG-2421: a routed command's result, once it ended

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


class _Recorder:
    """Stands in for the modal reporters so a check can read what was shown."""

    def __init__(self):
        self.shown = []

    def tell(self, title, text, detail="", icon="information"):
        self.shown.append({"title": title, "text": text, "detail": detail, "icon": icon})

    def last(self, icon=None):
        for entry in reversed(self.shown):
            if icon is None or entry["icon"] == icon:
                return entry
        return None


def main():  # noqa: PLR0915 - one linear evidence script, deliberately
    print("=" * 72)
    print("FoamCAD Parameters workspace GUI evidence (§5.5, FC8)")
    print("=" * 72)

    check(bool(FoamApp.GuiUp), "a real GUI session is active")

    import Gui.commands as commands
    import Gui.commands_param as param_gui
    import Gui.panel_param as panel

    # -- 1. registration ----------------------------------------------
    registered = set(FoamGui.listCommands())
    missing = sorted(set(param_gui.COMMANDS) - registered)
    check(
        not missing,
        f"all {len(param_gui.COMMANDS)} Parameters commands are registered with "
        f"FoamGui (missing: {missing})",
    )
    merged = commands.discover_family_commands()
    check(
        all(name in merged for name in param_gui.COMMANDS),
        "discover_family_commands() finds commands_param without help",
    )

    # -- 2. resources and the §3.10 / review_required disclosure -------
    for name, cls in sorted(param_gui.COMMANDS.items()):
        resources = cls().GetResources()
        if not check(
            bool(resources.get("MenuText")) and bool(resources.get("ToolTip")),
            f"{name} declares a menu text and a tooltip",
        ):
            break

    tip = param_gui.COMMANDS["FoamCAD_ParamBindDirectEdit"]().GetResources()["ToolTip"]
    check(
        "review_required" in tip,
        "the PARAM.BIND.DIRECT_EDIT tooltip discloses that the row is not "
        "certified automation-safe (§3.10)",
    )
    check(
        "not recovered" in tip.lower() or "not recovered CAD intent" in tip,
        "the same tooltip says it drives a direct edit, not recovered CAD intent "
        "(§14.4)",
    )
    safe_tip = param_gui.COMMANDS["FoamCAD_ParamRegister"]().GetResources()["ToolTip"]
    check(
        "review_required" not in safe_tip,
        "an automation-safe row is not given a disclosure it does not need",
    )

    # -- 3. availability tracks the registry, not a hardcoded rule -----
    check(
        param_gui.COMMANDS["FoamCAD_ParamSet"]().IsActive() is False,
        "commands are inactive with no document",
    )

    document = FoamApp.newDocument("ParamEvidence")
    box = document.addObject("Part::Box", "ParamBox")
    box.Length, box.Width, box.Height = 40.0, 30.0, 20.0
    document.recompute()
    QtWidgets.QApplication.processEvents()
    check(
        param_gui.COMMANDS["FoamCAD_ParamSet"]().IsActive() is False,
        "Set Parameter stays inactive in an open document with no registered parameter "
        "(committed rule: it needs a parameter)",
    )

    # -- 4. the panel is a real dock -----------------------------------
    try:
        panel.show_parameters_panel()
        dock = _dock("FoamCADParameters")
        check(dock is not None, "the Parameters panel creates a Qt dock")
        if dock is not None:
            dock._foamcad_auto_rebuild.setChecked(False)  # A6-10: this section drives the pending flow
        table = dock.findChild(QtWidgets.QTableWidget) if dock else None
        check(
            table is not None and table.columnCount() == len(panel._COLUMNS),
            f"the panel renders a {len(panel._COLUMNS)}-column parameter table",
        )
        buttons = [b.text() for b in dock.findChildren(QtWidgets.QPushButton)]
        check(
            len(buttons) >= len(param_gui.COMMANDS),
            f"the panel offers every family action ({len(buttons)} buttons)",
        )
        # PLAN-034 D16 b: the panel shows one line and the disclosure is the hover tip of that line
        labels = " ".join(lbl.text() + " " + lbl.toolTip() for lbl in dock.findChildren(QtWidgets.QLabel))
        check(
            "canonical" in labels and "§14.1" in labels,
            "the panel discloses canonical units and that driven parameters "
            "cannot be set (§14.1)",
        )
    except Exception as exc:  # noqa: BLE001
        check(False, f"the Parameters panel opens without exception: {exc}")

    # -- 5. the Register dialog assembles and produces a payload -------
    recorder = _Recorder()
    real_tell = panel._tell
    panel._tell = recorder.tell
    try:
        dialog, read = panel.build_register_dialog()
        fields = dialog._foamcad_fields
        check(
            fields["value"].decimals() >= 4 and fields["unit"].count() >= 2,
            "the Register dialog offers exact entry with a choice of unit",
        )
        # Drive it as a user would: a length in inches, so the payload proves
        # the panel hands the unit over rather than converting it.
        fields["name"].setText("Block length")
        fields["unit"].setCurrentIndex(fields["unit"].findText("in"))
        fields["value"].setValue(1.0)
        payload = read()
        check(
            payload["value"].unit == "in" and payload["value"].value == 1.0,
            f"the dialog sends 1 in unconverted; foamcad.cad.units resolves it "
            f"({payload['value']})",
        )
        result = param_gui.invoke("PARAM.REGISTER", **payload)
        check(result is not None and result.succeeded,
              f"PARAM.REGISTER through the dialog's payload: "
              f"{param_gui.outcome_text(result)}")
        stored = param_gui.artifact_payload(result, "parameter")
        check(
            param_gui.COMMANDS["FoamCAD_ParamSet"]().IsActive() is True,
            "Set Parameter becomes active once a parameter is registered",
        )
        check(
            stored is not None and abs(float(stored["value"]) - 25.4) < 1e-9,
            f"1 in was stored as 25.4 mm by the Facade, not by the panel "
            f"({stored and stored.get('value')})",
        )
        check(
            param_gui.canonical_unit(stored) == "mm" and stored["unit"] == "in",
            "the panel labels the stored value 'mm' although it was authored "
            "in inches (the 25.4 trap)",
        )

        rows = param_gui.parameter_rows()
        check(len(rows) == 1, f"PARAM.STUDY_CONTRACT returns the parameter set "
                              f"({len(rows)} row(s))")
        row = rows[0]

        # -- 6. Bind, through the bind dialog --------------------------
        objects = [box]
        bind_dialog, bind_read = panel.build_bind_dialog("property", row, objects)
        targets = bind_dialog._foamcad_fields["target"]
        offered = [targets.itemText(i) for i in range(targets.count())]
        check("Length" in offered,
              "the bind dialog offers the properties the object actually carries")
        targets.setEditText("Length")
        object_name, target = bind_read()
        bind = param_gui.invoke(
            "PARAM.BIND.PROPERTY",
            parameter=row["export_name"],
            object=object_name,
            property=target,
        )
        check(bind is not None and bind.succeeded,
              f"PARAM.BIND.PROPERTY: {param_gui.outcome_text(bind)}")
        panel.refresh()
        check(
            table is not None and table.rowCount() == 1,
            "the panel table renders the bound parameter",
        )
        check(
            table is not None and "ParamBox.Length" in table.item(0, 7).text(),
            "the table names the document property the parameter writes to",
        )
        # BUG-2484 (BUG-3523): a binding takes effect at once, so the box is now 25.4 mm (1 in) long.
        bound_volume = 25.4 * 30.0 * 20.0
        check(
            abs(box.Shape.Volume - bound_volume) < 1e-6,
            f"the bind wrote the parameter's value at once: V {box.Shape.Volume} == 25.4*30*20 = 15240 "
            f"(closed form)",
        )

        # -- 6b. §15.9: a read must not cost a revision ----------------
        #
        # The assertion this section exists for. The table used to be
        # PARAM.STUDY_CONTRACT's payload -- a *command* -- so opening the dock
        # and pressing Refresh each branched a revision, opened a document
        # transaction, wrote a journal entry and advanced the head. Measured
        # against the live Facade the panel is actually driving, through the
        # panel's own refresh path, not a stand-in for it.
        facade = commands.session(FoamApp.ActiveDocument)
        head_before = facade.head
        journal_before = len(facade.journal)
        for _ in range(5):
            panel.refresh()
            panel.show_parameters_panel()  # opening refreshes too
        check(
            facade.head == head_before,
            f"five panel refreshes and five opens leave the head at "
            f"{head_before} (now {facade.head})",
        )
        check(
            len(facade.journal) == journal_before,
            f"and write no journal entry ({journal_before} -> "
            f"{len(facade.journal)})",
        )
        check(
            table is not None and table.rowCount() == 1,
            "while still rendering the parameter (a read that read nothing "
            "would pass the two checks above for the wrong reason)",
        )

        # -- 7. §3.8: a design point typed into the panel, disclosed
        #       there, then measured -- no dialog and no modal (TI-F-018) --
        value_cell = lambda: table.item(0, panel._VALUE_COLUMN)  # noqa: E731
        check(
            bool(value_cell().flags() & QtCore.Qt.ItemIsEditable),
            "the Value cell of an undriven parameter is editable in place",
        )
        value_cell().setText("60 mm")
        pending = dock._foamcad_pending
        check(
            list(pending) == [row["export_name"]]
            and "60 mm" in pending[row["export_name"]][1],
            f"typing into the Value cell builds the design point ({pending})",
        )
        disclosure = dock._foamcad_disclosure.text()
        check(
            dock._foamcad_pending_box.isVisibleTo(dock)
            and "ParamBox.Length" in disclosure,
            "§3.8's disclosure, naming the property that will be written, is "
            "shown in the panel before anything changes",
        )
        check(
            abs(box.Shape.Volume - bound_volume) < 1e-6,
            f"and typing alone moved nothing: V {box.Shape.Volume}",
        )

        recorder.shown.clear()
        # BUG-3523: Apply runs PARAM.COMPARE, PARAM.REGENERATE and PARAM.COMPARE on the scheduler, each from the
        # previous one's `then`, and reports in the panel's result line; read that line once the chain ended.
        dock._foamcad_status.setText("")
        _settled(panel.apply_variant())
        _pump_until(lambda: dock._foamcad_status.text().startswith(("Variant generated", "Design point rejected")),
                    120.0)
        wait_idle(10.0)
        check(
            dock._foamcad_status.text().startswith("Variant generated"),
            f"Apply Variant (PARAM.REGENERATE): {dock._foamcad_status.text().splitlines()[:1]}",
        )
        volume = box.Shape.Volume
        check(
            abs(volume - 60.0 * 30.0 * 20.0) < 1e-6,
            f"the design point rebuilt the box: V {volume} == 60*30*20 = 36000 "
            f"(closed form)",
        )
        check(not recorder.shown,
              f"no modal box was shown for the variant ({recorder.shown})")
        detail = dock._foamcad_status.text()
        check(
            "before/after" in detail,
            "the panel's result line carries §3.8's before/after measurement",
        )
        # 25.4*30*20 = 15240 (the bound value) became 60*30*20 = 36000, so the delta is +20760.
        measured = [
            line for line in detail.splitlines() if line.strip().startswith("ParamBox")
        ]
        check(
            bool(measured) and "+20760" in measured[0],
            f"the reported volume delta is the closed-form +20760 mm^3: {measured}",
        )
        check(not dock._foamcad_pending_box.isVisibleTo(dock),
              "and the applied design point is no longer pending")

        # -- 7b. PARAM.SET: the other modifying row, and its §3.8 claim -
        value_cell().setText("45")
        check(
            "NOT rebuilt" in dock._foamcad_disclosure.text(),
            "the panel says Set Only changes no geometry (§3.8, honestly scoped)",
        )
        dock._foamcad_status.setText("")
        _settled(panel.set_only())
        _pump_until(lambda: dock._foamcad_status.text().startswith("Parameter set"), 60.0)
        wait_idle(10.0)
        set_line = dock._foamcad_status.text()
        check(
            set_line.startswith("Parameter set") and "committed" in set_line,
            f"Set Only (PARAM.SET): {set_line.splitlines()[:2]}",
        )
        check(
            abs(box.Shape.Volume - volume) < 1e-9,
            f"and the geometry has indeed not moved: V still {box.Shape.Volume}",
        )

        # -- 8. the §14.4 refusal, at bind time, modally ---------------
        second = param_gui.invoke(
            "PARAM.REGISTER",
            name="Pull distance",
            type="continuous",
            dimension="length",
            unit="mm",
            value=param_gui.Quantity(5.0, "mm"),
        )
        check(second is not None and second.succeeded,
              "a second parameter is registered for the §14.4 case")
        pull = [
            r
            for r in param_gui.parameter_rows()
            if r["display_name"] == "Pull distance"
        ][0]

        recorder.shown.clear()
        refused = _settled(param_gui.invoke(
            "PARAM.BIND.DIRECT_EDIT",
            parameter=pull["export_name"],
            object=box.Name,
            property="Distanse",
        ))
        panel._report_bind("direct_edit", "PARAM.BIND.DIRECT_EDIT", refused)
        check(
            refused is not None and not refused.succeeded,
            f"PARAM.BIND.DIRECT_EDIT to a property the node does not carry is "
            f"refused: {param_gui.outcome_text(refused)}",
        )
        shown = recorder.last()
        check(
            shown is not None and shown["icon"] == "critical",
            "the refusal reaches a modal critical dialog, not the report view",
        )
        check(
            shown is not None and "Distanse" in shown["text"],
            "the dialog carries the Facade's own words, naming the target",
        )
        check(
            shown is not None and "bind time" in shown["detail"],
            "the dialog says the refusal arrived at bind time, not at the first "
            "design point",
        )
        check(
            box.Shape.Volume == volume,
            "the refused binding left the geometry untouched",
        )

        recorder.shown.clear()
        accepted = _settled(param_gui.invoke(
            "PARAM.BIND.DIRECT_EDIT",
            parameter=pull["export_name"],
            object=box.Name,
            property="Width",
        ))
        panel._report_bind("direct_edit", "PARAM.BIND.DIRECT_EDIT", accepted)
        # BUG-3523: since W3-H the success disclosure is the panel's result line (TI-F-018), not a modal box.
        line = dock._foamcad_status.text()
        check(
            accepted is not None and accepted.succeeded,
            f"a §14.4 binding to a property that exists commits: "
            f"{param_gui.outcome_text(accepted)}",
        )
        check(
            line.startswith("Bound") and "not recovered CAD intent" in line and not recorder.shown,
            f"a successful §14.4 bind still says it is not recovered CAD intent, in the panel "
            f"({line.splitlines()[:1]}, modal {len(recorder.shown)})",
        )

        # -- 9. PARAM.COMPARE as the baseline the GUI keeps ------------
        snapshot = param_gui.artifact_payload(
            _settled(param_gui.invoke("PARAM.COMPARE")), "geometry_snapshot"
        )
        check(
            snapshot is not None and box.Name in snapshot["objects"],
            "PARAM.COMPARE measures the model into a snapshot the panel holds",
        )
        panel._BASELINE[0] = snapshot
        comparison = param_gui.artifact_payload(
            _settled(param_gui.invoke("PARAM.COMPARE", baseline=snapshot)), "geometry_comparison"
        )
        check(
            comparison is not None
            and param_gui.comparison_lines(comparison)
            and "unchanged" in " ".join(param_gui.comparison_lines(comparison)),
            "comparing a model with itself reports no change",
        )

        # -- 10. the study contract, written to disk -------------------
        with tempfile.TemporaryDirectory() as directory:
            contract = param_gui.invoke(
                "PARAM.STUDY_CONTRACT", output_dir=str(directory)
            )
            written = Path(directory) / "study-contract.json"
            check(written.is_file(), "PARAM.STUDY_CONTRACT writes study-contract.json")
            if written.is_file():
                data = json.loads(written.read_text(encoding="utf-8"))
                check(
                    len(data["parameters"]) == 2
                    and data["contract"] == "foamstudy-parameters",
                    f"the contract lists every parameter "
                    f"({len(data['parameters'])}) with its evaluation order",
                )
            check(
                contract is not None and contract.succeeded,
                f"PARAM.STUDY_CONTRACT: {param_gui.outcome_text(contract)}",
            )
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        check(False, f"the Parameters workflow runs without exception: {exc}")
    finally:
        panel._tell = real_tell

    existing = _dock("FoamCADParameters")
    if existing is not None:
        existing.close()
        existing.deleteLater()
    FoamApp.closeDocument(document.Name)

    print("=" * 72)
    if _failures:
        print(f"PARAMETERS GUI EVIDENCE: FAILED ({len(_failures)})")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("PARAMETERS GUI EVIDENCE: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None:
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
