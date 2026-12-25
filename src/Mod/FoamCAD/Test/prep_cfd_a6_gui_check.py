# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for A6 (prep / CFD), parity-completion wave A.

Drives, from the GUI harness rather than the facade, what the A6 brief asks to be reachable:

  * CF-3  the merged Defeature dock: live "faces removed: n", the convex/concave sense.
  * CF-2  the Repair Check dock: verdict, scorecard, per-finding Fix and Fix all.
  * CF-6  enclosure template choice (flow-length multiples), region CSV export/import, the
          "N regions need review" banner and Accept all.
  * options that no GUI path set before: Suggest Names flow direction, Bulk Rename regex /
          ignore case / group by, Select by Rule max area / normal axis, Volume Extract contact
          tolerance, Auto-Prep protect regions, Quality Report time budget / store.
  * SEM.REVIEW.RESOLVE, SEM.VOLUME.CLASSIFY and SEM.SURFACE.ADD_MEMBER from the Regions panel.
  * ribbon buttons for PREP.MESH_TO_SOLID, DOC.IMPORT.OBJ, CFD.DETECT_OPENINGS.

Run:  python Distribution/gui_evidence.py --script Test/prep_cfd_a6_gui_check.py
"""

from __future__ import annotations
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

import sys
import tempfile
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp
import FoamGui
import Part
from FoamApp import Vector as V
from job_wait import wait_idle  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def settle(seconds=0.6):
    end = time.time() + seconds
    app = QtWidgets.QApplication.instance()
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    wait_idle()


def window():
    return FoamGui.getMainWindow()


def dock(name):
    return window().findChild(QtWidgets.QDockWidget, name)


def select(doc, obj, *subs):
    FoamGui.Selection.clearSelection()
    if subs:
        for sub in subs:
            FoamGui.Selection.addSelection(doc.Name, obj.Name, sub)
    else:
        FoamGui.Selection.addSelection(doc.Name, obj.Name)


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


class Script:
    """Scripted answers for the modal QInputDialog calls the panels make."""

    def __init__(self, items=(), texts=()):
        self.items, self.texts = list(items), list(texts)

    def __enter__(self):
        self._item, self._text = QtWidgets.QInputDialog.getItem, QtWidgets.QInputDialog.getText
        script = self
        QtWidgets.QInputDialog.getItem = staticmethod(lambda *a, **k: (script.items.pop(0), True))
        QtWidgets.QInputDialog.getText = staticmethod(lambda *a, **k: (script.texts.pop(0), True))
        return self

    def __exit__(self, *exc):
        QtWidgets.QInputDialog.getItem, QtWidgets.QInputDialog.getText = self._item, self._text


def drive_bulk_rename(operation, values, group_by=None):
    """W3b: Bulk Rename is an Options-dock form (N9-18b), not a prompt chain.

    Opens the real command, picks ``operation``, fills the text rows in ``values`` (and the ``match``
    / ``group_by`` choices), ticks every listed region, and commits with a real Return key press.
    """
    from Gui import commands_regions as cr

    cr.BulkRename().Activated()
    settle(0.6)
    form = window().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    if form is None:
        return None
    fields = form._foamcad_fields
    fields["operation"][0].setCurrentText(operation)
    settle(0.3)
    for name, value in values.items():
        widget = fields[name][0]
        if hasattr(widget, "setCurrentText"):
            widget.setCurrentText(value)
        else:
            widget.setText(value)
    if group_by is not None:
        fields["group_by"][0].setCurrentText(group_by)
    listing = form.findChild(QtWidgets.QListWidget, "FoamCADBulkRenameRegions")
    for i in range(listing.count()):
        listing.item(i).setCheckState(QtCore.Qt.Checked)
    target = fields["find" if "find" in values else "template"][0]
    target.setFocus()
    settle(0.1)
    QtTest.QTest.keyClick(target, QtCore.Qt.Key_Return)
    settle(0.8)
    return form


def counted(dock):
    """The count shown once it is worked out (BUG-4777: on the preview lane, beside the window)."""
    settle(0.9)
    end = time.time() + 30
    while "calculating" in dock._foamcad_count.text() and time.time() < end:
        settle(0.2)
    return label_number(dock._foamcad_count.text())


def label_number(text):
    import re

    m = re.search(r"faces removed: (\d+)", text)
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ CF-3


def section_defeature():
    print("\nCF-3: one Defeature dock with a live count")
    from Gui import panel_document as pd

    doc = FoamApp.newDocument("A6Defeature")
    FoamApp.setActiveDocument(doc.Name)
    body = Part.makeBox(60, 50, 40)
    body = body.fuse(Part.makeCylinder(3, 2, V(40, 25, 40)))
    body = body.cut(Part.makeCylinder(2, 40, V(10, 10, 0)))
    target = add(doc, "Body", body.removeSplitter())
    cube = Part.makeBox(30, 30, 30)
    rounded = add(doc, "Rounded", cube.makeFillet(2.0, cube.Edges))
    select(doc, target)
    pd.show_defeature_rule_panel()
    d = dock("FoamCADDefeatureRule")
    if not check(d is not None, "the Defeature dock opens"):
        return
    check(all(d.findChild(QtWidgets.QCheckBox, "FoamCADDefeature_" + p) is not None for p in
              ("max_round_radius", "max_chamfer_width", "max_step_height", "max_boss_diameter",
               "max_protrusion_height", "max_emboss_depth", "min_aspect_ratio")),
          "every rule type of CF-3 has a control in the one dock")
    d._foamcad_holes_on.setChecked(True)
    d._foamcad_hole_diameter.setValue(6.0)
    hole_only = counted(d)
    check(hole_only is not None and hole_only >= 1, "ticking the hole rule shows a live count: %r" % d._foamcad_count.text())
    boss = d.findChild(QtWidgets.QCheckBox, "FoamCADDefeature_max_boss_diameter")
    boss.setChecked(True)
    with_boss = counted(d)
    check(with_boss is not None and hole_only is not None and with_boss > hole_only,
          "adding the boss rule raises the count (%s -> %s)" % (hole_only, with_boss))
    before = len(doc.Objects)
    check(before == 2, "counting never changed the document (%d objects)" % before)

    d._foamcad_holes_on.setChecked(False)
    boss.setChecked(False)
    select(doc, rounded)
    rr = d.findChild(QtWidgets.QCheckBox, "FoamCADDefeature_max_round_radius")
    rr.setChecked(True)
    sense = d.findChild(QtWidgets.QComboBox, "FoamCADDefeatureSense")
    sense.setCurrentIndex(sense.findText("any"))
    any_n = counted(d)
    sense.setCurrentIndex(sense.findText("concave"))
    concave_n = counted(d)
    sense.setCurrentIndex(sense.findText("convex"))
    convex_n = counted(d)
    check(any_n and any_n > 0 and concave_n == 0 and convex_n == any_n,
          "a filleted box: any=%s, concave-only=%s, convex-only=%s" % (any_n, concave_n, convex_n))
    d.close()
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ CF-2


def section_repair():
    print("\nCF-2: Repair is Check / Fix / Advanced")
    from Gui import repair_check
    from foamcad.prep import checkfix  # noqa: F401
    from Gui.ribbon_spec import RIBBON_SPEC

    repair = next(t for t in RIBBON_SPEC if t.label == "Repair")
    check([g.label for g in repair.groups] == ["Check", "Fix", "Advanced"],
          "the Repair tab has exactly Check, Fix, Advanced: %s" % [g.label for g in repair.groups])
    faces = []
    for g in repair.groups:
        for b in g.buttons:
            faces.append(b.facade)
            faces.extend(m.facade for m in b.menu)
    check(faces.count("PREP.REMOVE_SMALL") == 1, "Small Faces appears once on the tab (UX-0.6)")

    doc = FoamApp.newDocument("A6Repair")
    FoamApp.setActiveDocument(doc.Name)
    unsewn = add(doc, "Unsewn", Part.makeCompound(Part.makeBox(20, 20, 20).Faces))
    select(doc, unsewn)
    repair_check.show_check_panel()
    settle(0.5)
    wait_idle()
    d = dock(repair_check.DOCK_NAME)
    if not check(d is not None, "the Check dock opens"):
        return
    check(d._foamcad_verdict.text().startswith("Ready for export: NO"), "verdict: %r" % d._foamcad_verdict.text())
    check(d._foamcad_score.rowCount() >= 5, "the scorecard lists %d checks" % d._foamcad_score.rowCount())
    fix = next((b for b in d.findChildren(QtWidgets.QPushButton)
                if b.objectName().startswith("FoamCADRepairFix_")), None)
    check(fix is not None and fix.isEnabled(), "a finding with an automatic fix has an enabled Fix button")
    texts = " ".join(l.text() for l in d.findChildren(QtWidgets.QLabel))
    check("does not mesh" in texts, "the dock says it makes no meshing claim")
    before = len(doc.Objects)
    if fix is not None:
        fix.click()
        settle(1.0)
        wait_idle()
        settle(0.3)
    check(len(doc.Objects) == before + 1, "Fix on one finding adds one repaired body (%d -> %d)" % (before, len(doc.Objects)))
    check("fixed" in d._foamcad_status.text(), "status: %r" % d._foamcad_status.text())
    check("Ready for export: YES" in d._foamcad_verdict.text(), "re-checked verdict: %r" % d._foamcad_verdict.text())
    d.close()
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ CF-6


def option_docks():
    return [x for x in window().findChildren(QtWidgets.QDockWidget) if getattr(x, "_foamcad_apply_button", None) is not None]


def section_enclosure():
    print("\nCF-6: enclosure template from flow-length multiples")
    doc = FoamApp.newDocument("A6Encl")
    FoamApp.setActiveDocument(doc.Name)
    body = add(doc, "Body", Part.makeBox(100, 40, 30))
    select(doc, body)
    FoamGui.runCommand("FoamCAD_EnclosureBox")
    settle(0.8)
    docks = option_docks()
    if not check(bool(docks), "the Create Enclosure options dock opens"):
        return
    d = docks[-1]
    f = d._foamcad_fields
    check("template" in f, "the panel offers a Template choice")
    value = lambda n: f[n][0].value()
    check((value("upstream"), value("downstream"), value("side")) == (500.0, 1000.0, 500.0),
          "External defaults are 5 L / 10 L / 5 L of the 100 mm flow length: %s" %
          ((value("upstream"), value("downstream"), value("side")),))
    f["template"][0].setCurrentIndex(f["template"][0].findText("Ground"))
    settle(0.3)
    check(value("bottom") == 0.0 and value("upstream") == 500.0, "Ground puts the floor on the model (bottom 0)")
    f["template"][0].setCurrentIndex(f["template"][0].findText("Wind tunnel"))
    settle(0.3)
    check(value("upstream") == 200.0 and value("downstream") == 500.0, "Wind tunnel is 2 L upstream, 5 L downstream")
    f["upstream"][0].setValue(123.0)
    settle(0.3)
    check(f["template"][0].currentText() == "Custom", "typing a clearance makes the template Custom")
    f["template"][0].setCurrentIndex(f["template"][0].findText("External"))
    settle(0.3)
    d._foamcad_apply_button.click()
    settle(1.0)
    made = [o for o in doc.Objects if o.Name.startswith("Enclosure")]
    check(bool(made) and abs(made[0].Shape.BoundBox.XLength - 1600.0) < 1e-6,
          "Done builds the External box, 1600 mm long: %s" % [round(o.Shape.BoundBox.XLength, 3) for o in made])
    for x in option_docks():
        x._foamcad_close()
    FoamApp.closeDocument(doc.Name)


def section_regions():
    print("\nCF-6 and the review verbs: Regions panel banner, accept-all, CSV, resolve, classify, add member")
    from Gui import panel
    from Gui.commands import invoke, session
    from foamcad.semantic.region import ReviewState

    doc = FoamApp.newDocument("A6Regions")
    FoamApp.setActiveDocument(doc.Name)
    body = add(doc, "Block", Part.makeBox(10, 10, 10))
    for name, role, face in (("Inlet", "inlet", "Block.Face1"), ("Outlet", "outlet", "Block.Face2"),
                             ("Wall", "wall", "Block.Face3")):
        _settled(invoke("SEM.SURFACE.CREATE", name=name, role=role, members=[face]))
    _settled(invoke("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"]))
    regions = {r.display_name: r for r in session(doc)._regions.regions.values()}
    d = panel.show_named_regions_panel()
    settle(0.5)
    banner = d._foamcad_review_banner
    check(not banner.isVisible(), "no banner while nothing awaits review")

    for name in ("Inlet", "Outlet"):
        regions[name].review_state = ReviewState.PENDING_REVIEW
    panel._refresh(d)
    settle(0.3)
    check(banner.isVisible() and d._foamcad_review_text.text() == "2 regions need review",
          "banner: %r" % d._foamcad_review_text.text())

    # SEM.REVIEW.RESOLVE from the panel (reject one so it is not accepted by accept-all).
    surfaces = d._foamcad_tables["Surfaces"]
    d._foamcad_tabs.setCurrentIndex(d._foamcad_tabs.indexOf(surfaces))
    row = next(i for i in range(surfaces.rowCount()) if surfaces.item(i, 1).text() == "Outlet")
    surfaces.selectRow(row)
    d._foamcad_note.setText("checked by eye")   # A6-09: the note is typed in the panel, not prompted for
    panel._resolve(d, "accept")
    settle(0.3)
    check(regions["Outlet"].review_state is ReviewState.REVIEWED_OK, "Accept Mapping resolves the selected region")
    check(d._foamcad_review_text.text() == "1 region needs review", "banner now: %r" % d._foamcad_review_text.text())

    d._foamcad_note.setText("all good")
    panel._accept_all(d)
    _idle()
    settle(0.3)
    regions = {r.display_name: r for r in session(doc)._regions.regions.values()}  # fresh after a routed write
    check(regions["Inlet"].review_state is ReviewState.REVIEWED_OK and not banner.isVisible(),
          "Accept all clears the queue and hides the banner")

    # CSV round trip through the panel's own functions.
    inlet_id = next(key for key, r in session(doc)._regions.regions.items() if r.display_name == "Inlet")
    path = str(Path(tempfile.gettempdir()) / "a6_regions.csv")
    Path(path).unlink(missing_ok=True)
    exported = panel._export_csv(d, path)
    _idle()
    check(exported == path and Path(path).exists(), "Export CSV writes a file")
    text = Path(path).read_text(encoding="utf-8").replace("Inlet", "Velocity inlet")
    Path(path).write_text(text, encoding="utf-8")
    panel._import_csv(d, path)
    _idle()
    settle(0.3)
    # BUG-2642: key the fresh read by stable id; once renamed there is no region called "Inlet" to look up.
    renamed = session(doc)._regions.regions[inlet_id].display_name
    regions = {r.display_name: r for r in session(doc)._regions.regions.values()}  # fresh after a routed write
    check(renamed == "Velocity inlet", "Import CSV renames by stable id: %r" % renamed)

    # SEM.VOLUME.CLASSIFY from the Volumes tab.
    volumes = d._foamcad_tables["Volumes"]
    d._foamcad_tabs.setCurrentIndex(d._foamcad_tabs.indexOf(volumes))
    if check(volumes.rowCount() >= 1, "the Volumes tab lists the volume region"):
        volumes.selectRow(0)
        from foamcad.naming.handlers import VOLUME_ROLES

        role = sorted(r.value for r in VOLUME_ROLES if r != regions["Air"].role)[0]
        menu = panel._classify(d)   # A6-09: a role menu, not a prompt
        next(action for action in menu.actions() if action.text() == role).trigger()
        menu.close()
        _idle()
        settle(0.3)
        regions = {r.display_name: r for r in session(doc)._regions.regions.values()}  # fresh after a routed write
        check(regions["Air"].role.value == role, "Classify sets the volume role to %s (now %s)" % (role, regions["Air"].role.value))

    # SEM.SURFACE.ADD_MEMBER from selected faces.
    d._foamcad_tabs.setCurrentIndex(d._foamcad_tabs.indexOf(surfaces))
    row = next(i for i in range(surfaces.rowCount()) if surfaces.item(i, 1).text() == "Wall")
    surfaces.selectRow(row)
    select(doc, body, "Face4", "Face5")
    panel._add_members(d)
    settle(0.3)
    after = [r for r in session(doc).named_regions() if r["display_name"] == "Wall"][0]["member_count"]
    check(after == 3, "Add Selected Faces extends the region from 1 to 3 faces (now %s)" % after)
    d.close()
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ options


def section_options():
    print("\nOptions that no GUI path set before")
    from Gui import commands_autoprep, commands_quality, commands_regions as cr
    from Gui.commands import extract_leak_params, invoke, session

    doc = FoamApp.newDocument("A6Options")
    FoamApp.setActiveDocument(doc.Name)
    body = add(doc, "Block", Part.makeBox(60, 50, 40))

    # SEM.SUGGEST_NAMES flow_direction
    seen = []
    real = cr.invoke
    cr.invoke = lambda op, **p: (seen.append((op, p)), real(op, **p))[1]
    try:
        select(doc, body)
        # A6-09: the flow direction is a field of the Suggest Names form (no prompt any more).
        cr.SuggestNames().Activated()
        settle(0.6)
        form = window().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if form is not None:
            form._foamcad_fields["flow_direction"][0].setCurrentText("+X")
            form._foamcad_apply_button.click()
        _idle()
        settle(0.3)
        check(any(op == "SEM.SUGGEST_NAMES" and p.get("flow_direction") == [1.0, 0.0, 0.0] for op, p in seen),
              "Suggest Names sends flow_direction: %s" % [p for op, p in seen if op == "SEM.SUGGEST_NAMES"])

        # SEM.BULK_RENAME regex / ignore_case / group_by
        _settled(invoke("SEM.SURFACE.CREATE", name="inlet one", role="inlet", members=["Block.Face1"]))
        _settled(invoke("SEM.SURFACE.CREATE", name="inlet two", role="inlet", members=["Block.Face2"]))
        seen.clear()
        try:
            drive_bulk_rename("find_replace", {"find": "^INLET", "replace": "Velocity",
                                               "match": "Regular expression, ignore case"})
            settle(0.3)
            check(any(op == "SEM.BULK_RENAME" and p.get("regex") is True and p.get("ignore_case") is True
                      for op, p in seen), "Bulk Rename sends regex and ignore_case: %s" % seen[-1:])
            names = sorted(r.display_name for r in session(doc)._regions.regions.values())
            check(names == ["Velocity one", "Velocity two"], "the regex rename took effect: %s" % names)
            seen.clear()
            drive_bulk_rename("number_sequentially", {"template": "{role}_{index:02}"}, group_by="role")
            settle(0.3)
            check(any(op == "SEM.BULK_RENAME" and p.get("group_by") == "role" for op, p in seen),
                  "Bulk Rename sends group_by: %s" % seen[-1:])
        finally:
            pass
    finally:
        cr.invoke = real

    # DIRECT.SELECT.RULE quick filters
    from Gui import panel_rules

    panel_rules.show_rules_panel("Block")
    settle(0.4)
    d = dock("FoamCADSelectionRules")

    def rule_preview(d):  # BUG-2629: the rule preview lands from the preview lane's worker
        landed = []
        d._foamcad_preview_done = landed.append
        result = panel_rules.preview_rule(d)
        if result is not None and getattr(result.status, "value", "") == "RUNNING":
            deadline = time.monotonic() + 60
            while not landed and time.monotonic() < deadline:
                settle(0.1)
            result = landed[-1] if landed else None
        return result
    d._foamcad_normal_axis.setCurrentIndex(d._foamcad_normal_axis.findText("Z axis"))
    result = rule_preview(d)
    faces = panel_rules.match_payload(result)["faces"] if result is not None and panel_rules.match_payload(result) else None
    check(faces is not None and len(faces) == 2, "normal parallel to Z selects the 2 end faces: %s" % faces)
    d._foamcad_normal_axis.setCurrentIndex(0)
    d._foamcad_max_area.setValue(2500.0)
    result = rule_preview(d)
    faces = panel_rules.match_payload(result)["faces"] if result is not None and panel_rules.match_payload(result) else None
    check(faces is not None and len(faces) == 4, "faces smaller than 2500 mm^2 are the 4 side faces: %s" % faces)

    # A6-31: plain predicate names, a pick box for the target, Save as selection (one undo step)
    box = d._foamcad_kind_box
    labels = [box.itemText(i) for i in range(box.count())]
    check(labels and not any("_" in text for text in labels) and "Area between" in labels,
          "A6-31 the condition list reads in plain words: %s" % labels[:6])
    pick = d.findChild(QtWidgets.QPushButton, "FoamCADRulesPickTarget")
    d._foamcad_target.setText("")
    FoamGui.Selection.clearSelection()
    check(pick is not None and pick.isCheckable(), "A6-31 the target has a checkable Pick in view button")
    if pick is not None:
        pick.setChecked(True)
        settle(0.2)
        armed = pick.isChecked()
        select(doc, body)
        settle(0.4)
        check(armed and d._foamcad_target.text() == "Block" and not pick.isChecked(),
              "A6-31 the next pick fills the target and releases the box (armed %s, target %r, still down %s)"
              % (armed, d._foamcad_target.text(), pick.isChecked()))
    d._foamcad_target.setText("Block")
    d._foamcad_rule_name.setText("small sides")
    result = rule_preview(d)
    save = d.findChild(QtWidgets.QPushButton, "FoamCADRuleSaveSelection")
    check(save is not None and save.isEnabled(), "A6-31 Save as selection is offered after a matching preview")
    if save is not None and save.isEnabled():
        before = doc.UndoCount
        save.click()
        names = []
        for _ in range(20):
            settle(0.2)
            names = [row.get("display_name") for row in session(doc).selection_sets()]  # BUG-2642: rows carry display_name
            if "small sides" in names:
                break
        check("small sides" in names and doc.UndoCount == before + 1,
              "A6-31 the match is a saved selection in one undo step (%s, undo %d -> %d)"
              % (names, before, doc.UndoCount))
    d.close()

    # pure option -> parameter mappings
    params = extract_leak_params({"leak_max_gap": 10.0, "contact_tolerance": 0.5})
    check("contact_tolerance" in params and extract_leak_params({"contact_tolerance": 0.0}) == {},
          "Volume Extract sends contact_tolerance only when set: %s" % params)
    ap = commands_autoprep.autoprep_params({"preset": "external_aero", "protect_regions": "Inlet, Wall"}, [])
    check(ap.get("protect_regions") == ["Inlet", "Wall"], "Auto-Prep sends protect_regions: %s" % ap.get("protect_regions"))
    names = [f.name for f in commands_quality.QualityReport.fields()]
    check("time_budget_s" in names and "store" in names, "Quality Report offers time budget and store")
    scope = {"target": ["Block"], "edges": []}
    values = {f.name: f.default for f in commands_quality.QualityReport.fields()}
    values["store"] = False
    out = commands_quality.payload(scope, values)
    check(out.get("store") is False and out.get("time_budget_s") == 120.0, "Quality Report payload: store=%s budget=%s" % (out.get("store"), out.get("time_budget_s")))
    FoamApp.closeDocument(doc.Name)


def section_buttons():
    print("\nRibbon buttons for MESH_TO_SOLID, IMPORT.OBJ, DETECT_OPENINGS")
    from Gui.ribbon_spec import iter_buttons

    registered = set(FoamGui.listCommands())
    for facade, command in (("PREP.MESH_TO_SOLID", "FoamCAD_MeshToSolid"), ("DOC.IMPORT.OBJ", "FoamCAD_ImportObj"),
                            ("CFD.DETECT_OPENINGS", "FoamCAD_DetectOpenings")):
        found = [(t.label, b.label) for t, _g, b in iter_buttons() if b.facade == facade and b.action == command]
        check(bool(found) and command in registered, "%s: ribbon button %s, command registered" % (facade, found))


def main():
    for section in (section_defeature, section_repair, section_enclosure, section_regions, section_options,
                    section_buttons):
        try:
            section()
        except Exception:  # noqa: BLE001 - a crash in one section must not hide the others
            import traceback

            check(False, "%s raised:\n%s" % (section.__name__, traceback.format_exc()))
    print()
    if _failures:
        print("A6 GUI CHECK: FAILED (%d)" % len(_failures))
        for f in _failures:
            print("  - %s" % f)
        return 1
    print("A6 GUI CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
