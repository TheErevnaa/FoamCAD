# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automated live-Qt checks for FC2/FC3/FC4/FC11 GUI deliverables."""

from __future__ import annotations
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

from job_wait import wait_idle  # noqa: E402
import os
import tempfile
import time
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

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


def _close_dock(name):
    dock = _dock(name)
    if dock is not None:
        dock.close()
        dock.deleteLater()


def _pump_until(condition, timeout=180.0):
    import time  # noqa: PLC0415
    end = time.time() + timeout
    while not condition() and time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)
    return condition()


def _validated(publish_panel, dock):
    """W7-X27 (BUG-3502): the gate's rows once the routed PUB.VALIDATE_PACKAGE has answered and the panel shows them.

    `validate_package` runs through the scheduler and returns [] before the answer arrives (PLAN-019 P3); reading
    it inline read the panel before the gate had run."""
    got = []
    publish_panel.validate_package(dock, then=got.append)
    _pump_until(lambda: bool(got))
    wait_idle()
    return got[0] if got else None


def _published(publish_panel, dock):
    """W7-X27 (BUG-3502): `publish_package`'s Receipt result once the routed PUB.PUBLISH_PACKAGE ended and the panel
    finished with it (a refusal asks the gate again before the status line is written). The panel returns the result
    only for an inline run, so the check chains onto the panel's own `then` to receive it: a spy, not a second
    call."""
    got = []
    original = publish_panel.helpers.invoke_background

    def spy(command_id, *, then=None, **params):
        def chained(result):
            if then is not None:
                then(result)
            got.append(result)
        return original(command_id, then=chained, **params)

    publish_panel.helpers.invoke_background = spy
    try:
        publish_panel.publish_package(dock)
    finally:
        publish_panel.helpers.invoke_background = original
    _pump_until(lambda: bool(got))
    wait_idle()
    return got[0] if got else None


def main():
    print("=" * 72)
    print("FoamCAD automated GUI workflow evidence")
    print("=" * 72)
    check(bool(FoamApp.GuiUp), "a real GUI session is active")
    window = FoamGui.getMainWindow()
    check(isinstance(window, QtWidgets.QMainWindow), "the FoamCAD main window is available")

    import Gui.commands as commands
    import Gui.panel as panels
    import Gui.autosave as autosave

    registered = set(FoamGui.listCommands())
    expected = set(commands.COMMANDS)
    check(not (expected - registered), f"all {len(expected)} curated commands are registered")

    # The per-family modules (`commands_<family>.py`) are merged in by
    # `discover_family_commands`, and a family that fails to import is *reported
    # and skipped* -- deliberately, so a broken family cannot cost the product
    # its workbenches. The cost of that choice is that a family which silently
    # stopped loading looks exactly like a family that was never written, so it
    # has to be asserted here rather than inferred from a clean startup.
    try:
        import Gui.commands_direct as direct_family

        missing = sorted(set(direct_family.COMMANDS) - registered)
        check(not missing,
              f"all {len(direct_family.COMMANDS)} Direct Edit family commands are "
              f"registered ({missing} missing)")
        check(sorted(direct_family.TOOLBAR) == sorted(direct_family.COMMANDS),
              "the Direct Edit family toolbar names exactly its own commands")

        # A registered name is not yet a usable button: FoamCAD asks each
        # command for its resources and its availability before it can draw one.
        # 3.10 lives in the first of those -- the tooltip is where an uncertified
        # row discloses itself -- so both are exercised on a real instance.
        broken = []
        for name in sorted(direct_family.COMMANDS):
            try:
                resources = FoamGui.Command.get(name).getInfo()
                if not resources.get("menuText") or not resources.get("toolTip"):
                    broken.append(f"{name}: empty menu text or tooltip")
            except Exception as exc:
                broken.append(f"{name}: {exc}")
        check(not broken, f"every Direct Edit family command reports resources ({broken})")
    except Exception as exc:
        direct_family = None
        check(False, f"the Direct Edit command family loads and registers: {exc}")

    document = FoamApp.newDocument("GuiEvidence")
    box = document.addObject("Part::Box", "EvidenceBox")
    box.Length = 20
    box.Width = 30
    box.Height = 40
    document.recompute()
    FoamApp.setActiveDocument(document.Name)
    QtWidgets.QApplication.processEvents()
    # Resolve by stable document name.  A preceding GUI evidence script may
    # leave Qt's active-document pointer one event behind even though the GUI
    # document and its view already exist; that scheduling detail is not a
    # product failure and must not make a combined unattended run flaky.
    gui_document = FoamGui.getDocument(document.Name)
    check(gui_document is not None, "the GUI document view is available")
    if gui_document is not None:
        gui_document.activeView().viewAxonometric()
        gui_document.activeView().fitAll()

    # Availability is the capability registry's answer, not a hardcoded one, and
    # it needs a document to answer at all. With one open, every V1 gui=required
    # row in the Direct Edit family must be active: an inactive button is the
    # matrix promising what the product refuses.
    if direct_family is not None:
        inactive = sorted(
            name for name, cls in direct_family.COMMANDS.items() if not cls().IsActive()
        )
        check(not inactive,
              f"every Direct Edit family command is active with a document open "
              f"({inactive} inactive)")

    try:
        panels.show_feature_browser_panel()
        dock = _dock("FoamCADFeatureBrowser")
        check(dock is not None, "the parametric Feature Browser creates a Qt dock")
        if dock:
            tree = dock.findChild(QtWidgets.QTreeWidget)
            check(tree is not None and tree.topLevelItemCount() >= 1, "Feature Browser renders document objects")
    except Exception as exc:
        check(False, f"Feature Browser opens without exception: {exc}")

    try:
        panels.show_creation_panel("box")
        dock = _dock("FoamCADCreationPanel")
        check(dock is not None, "the exact-entry creation panel creates a Qt dock")
        if dock:
            spins = dock.findChildren(QtWidgets.QDoubleSpinBox)
            buttons = dock.findChildren(QtWidgets.QPushButton)
            check(len(spins) >= 3, "creation panel exposes exact numeric dimensions")
            check(any(button.text() for button in buttons), "creation panel exposes an executable action")
    except Exception as exc:
        check(False, f"creation panel opens without exception: {exc}")

    try:
        panels.show_section_panel()
        dock = _dock("FoamCADSectionEdit")
        check(dock is not None, "the Section panel creates a Qt dock")
        if dock:
            controls = dock.findChildren(QtWidgets.QAbstractButton)
            check(bool(controls), "Section panel exposes interactive controls")

            # 3.10 runs both ways. The panel used to disclose that section
            # *editing* was not a committed capability, which was true and
            # right while DIRECT.SECTION_EDIT carried facade=not_committed. It
            # is committed and corpus-certified now, so that text would be a
            # stale disclosure -- a product understating what it does until
            # nobody trusts its disclosures at all. This asserts the current
            # text is the true one.
            labels = " ".join(lbl.text() for lbl in dock.findChildren(QtWidgets.QLabel))
            check("not yet a committed" not in labels,
                  "Section panel no longer claims section editing is uncommitted")
            # BUG-362: commit 7a45b7a2b2 (2026-09-29) deliberately took internal
            # operation ids out of the panel's user-facing text, so the split is
            # disclosed in words: the view-only buttons, then "Cut here" as a
            # real edit with its "Cut keeps" control.  The old assertion looked
            # for the literal "DIRECT.SECTION_EDIT" and was stale, not the panel.
            check("view only" in labels.lower() and "real edit" in labels.lower()
                  and "Cut keeps" in labels,
                  "Section panel discloses the view/edit split in words and "
                  "names the control that picks the half the edit keeps")

            buttons = [b.text() for b in dock.findChildren(QtWidgets.QPushButton)]
            check("Cut here" in buttons,
                  f"Section panel offers the committed cut ({buttons})")
            # Which half survives is the panel's own control, never inferred
            # from the view clip: see Gui/panel.py:_cut_section for why a guess
            # about Coin's plane convention is not one worth making.
            keep = getattr(dock, "_foamcad_keep", None)
            check(keep is not None
                  and [keep.itemText(i) for i in range(keep.count())]
                  == ["below the plane", "above the plane"],
                  "Section panel names which half the cut keeps, in words")

            # Drive it: the panel must reach the Facade and land on the closed
            # form, not merely render a button.
            cut_doc = FoamApp.newDocument("SectionCutEvidence")
            cut_box = cut_doc.addObject("Part::Box", "SectionBox")
            cut_box.Length, cut_box.Width, cut_box.Height = 40, 30, 20
            cut_doc.recompute()
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(cut_doc.Name, cut_box.Name)
            dock._foamcad_axis.setCurrentIndex(2)   # Z
            dock._foamcad_offset.setValue(12.0)
            dock._foamcad_keep.setCurrentIndex(0)   # below the plane
            result = panels._cut_section(dock)
            _idle()
            check(result is not None, "Section panel's cut reached the Facade")
            nodes = [o for o in cut_doc.Objects if o.Name.startswith("SectionEdit")]
            check(bool(nodes), "the cut created a Direct Edit Stack node (3.9)")
            if nodes:
                volume = nodes[-1].Shape.Volume
                check(abs(volume - 40 * 30 * 12) < 1e-6,
                      f"the cut kept the half its own control names: V {volume} "
                      f"== 40*30*12 = 14400 (closed form)")
            FoamApp.closeDocument(cut_doc.Name)
    except Exception as exc:
        check(False, f"Section panel opens and cuts without exception: {exc}")

    try:
        from Gui.viewprovider import ViewProviderDirectEdit

        edit = document.addObject("Part::FeaturePython", "DragEvidence")
        edit.addProperty("App::PropertyLink", "Base")
        edit.addProperty("App::PropertyStringList", "Targets")
        edit.addProperty("App::PropertyStringList", "TargetSignatures")
        edit.addProperty("App::PropertyLength", "Distance")
        edit.addProperty("App::PropertyString", "EditKind")
        edit.Base = box
        edit.Targets = ["Face1"]
        edit.TargetSignatures = []
        edit.Distance = 0.0
        edit.EditKind = "pull_planar"
        provider = ViewProviderDirectEdit(edit.ViewObject)
        provider.attach(edit.ViewObject)
        check(provider.setEdit(edit.ViewObject), "a direct-edit Coin dragger binds to a face")
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.processEvents()
        options = _dock("FoamCADOptions")
        check(options is not None or getattr(provider, "_dragger", None) is not None, "the direct edit creates an interaction session")
        provider.unsetEdit(edit.ViewObject)
    except Exception as exc:
        check(False, f"direct-edit dragger constructs without exception: {exc}")

    # -- Validate and Publish family (5.6, FC9) -------------------------
    #
    # The publication gate is the one refusal a user cannot be left to guess
    # at: Contract E.4 refuses by default, so a Publish button that says only
    # "rolled back" sends its user looking for a bug instead of a finding.
    # This drives the real gate on a document that cannot be published and
    # asserts that the findings reach the panel -- and that the refused
    # publish wrote nothing at all, which is 3.12's half of the same rule.
    try:
        import os as _os

        import Gui.commands_publish as publish_family
        import Gui.panel_publish as publish_panel

        FoamApp.setActiveDocument(document.Name)

        missing = sorted(set(publish_family.COMMANDS) - set(FoamGui.listCommands()))
        check(not missing,
              f"all {len(publish_family.COMMANDS)} Validate and Publish family "
              f"commands are registered ({missing} missing)")

        broken = []
        for name in sorted(publish_family.COMMANDS):
            try:
                resources = FoamGui.Command.get(name).getInfo()
                if not resources.get("menuText") or not resources.get("toolTip"):
                    broken.append(f"{name}: empty menu text or tooltip")
            except Exception as exc:
                broken.append(f"{name}: {exc}")
        check(not broken, f"every publish family command reports resources ({broken})")

        inactive = sorted(
            name for name, cls in publish_family.COMMANDS.items() if not cls().IsActive()
        )
        check(not inactive,
              f"every publish family command is active with a document open "
              f"({inactive} inactive)")

        # 5.6 was a name in the workbench list with no toolbar behind it,
        # because `_build_ui` skips a workspace whose command tuple is empty.
        # Activation is the only thing that proves the tuple reached Qt.
        FoamGui.activateWorkbench("FoamCADValidatePublish")
        QtWidgets.QApplication.processEvents()
        toolbars = [
            bar for bar in window.findChildren(QtWidgets.QToolBar)
            if bar.windowTitle() == "FoamCAD Validate and Publish"
        ]
        check(bool(toolbars),
              "the Validate and Publish workspace draws a toolbar")
        if toolbars:
            actions = [a.objectName() for a in toolbars[0].actions()]
            check(set(publish_family.PUBLISH_TOOLBAR) <= set(actions),
                  f"every publish toolbar button reached Qt ({actions})")

        FoamGui.activateWorkbench("FoamCADPrepare")
        QtWidgets.QApplication.processEvents()
        prepare = [
            bar for bar in window.findChildren(QtWidgets.QToolBar)
            if bar.windowTitle() == "FoamCAD Prepare"
        ]
        if prepare:
            actions = [a.objectName() for a in prepare[0].actions()]
            check(set(publish_family.ENCLOSURE_TOOLBAR) <= set(actions),
                  f"the two far-field shapes sit beside the box in Prepare "
                  f"(5.3): {actions}")

        publish_panel.show_publish_panel()
        dock = _dock("FoamCADValidatePublish")
        check(dock is not None, "the Validate and Publish panel creates a Qt dock")

        if dock is not None:
            package = tempfile.mkdtemp(prefix="foamcad-publish-evidence-")
            dock._foamcad_directory.setText(package)

            # Its own document, on purpose. The shared evidence document's box
            # is consumed by the dragger feature above, so `top_level_objects`
            # rightly reports no readable shape and the gate answers "not
            # checked" -- honest, but it would prove nothing about the
            # partition gates. A clean box gives six unnamed external faces,
            # which is what 12.16 is meant to refuse.
            pub_doc = FoamApp.newDocument("PublishEvidence")
            pub_box = pub_doc.addObject("Part::Box", "PublishBox")
            pub_box.Length, pub_box.Width, pub_box.Height = 10, 10, 10
            pub_doc.recompute()
            FoamApp.setActiveDocument(pub_doc.Name)

            rows = _validated(publish_panel, dock)
            check(rows is not None, "the publication gate answered (routed PUB.VALIDATE_PACKAGE)")
            rows = rows or []
            check(bool(rows),
                  f"the publication gate reports blocking findings on an "
                  f"unnamed document ({len(rows)} found)")
            check(dock._foamcad_findings.rowCount() == len(rows),
                  "every blocking finding gets a row in the panel, not a count")
            check("REFUSED" in dock._foamcad_gate.text(),
                  f"the gate line says publication is refused "
                  f"({dock._foamcad_gate.text()!r})")
            check("NOT CHECKED" not in dock._foamcad_gate.text(),
                  "the gate examined the boundary partition on a readable "
                  "document, and says so")
            found = {row["finding_id"] for row in rows}
            check("PARTITION.UNASSIGNED_FACE" in found,
                  f"the unnamed faces are named as the reason (12.16): {sorted(found)}")
            unassigned = sum(
                row["finding_id"] == "PARTITION.UNASSIGNED_FACE" for row in rows
            )
            check(dock._foamcad_open_unassigned.text() ==
                  f"Open Unassigned ({unassigned})",
                  "the publish shortcut displays the current unassigned count")
            check(any(row["next_step"] for row in rows),
                  "at least one blocking finding carries the step that clears it")
            if rows:
                first_row = dock._foamcad_findings.item(0, 0).text()
                check(bool(first_row) and "." in first_row,
                      f"the panel shows the stable finding ID (13.4): {first_row!r}")
                check(bool(dock._foamcad_findings.item(0, 2).text()),
                      "the panel shows why the finding blocks publication")

            result = _published(publish_panel, dock)
            check(result is not None and not result.succeeded,
                  "PUB.PUBLISH_PACKAGE refuses an unpublishable document")
            check(not _os.listdir(package),
                  f"the refused publish wrote nothing (3.12: atomic or "
                  f"nothing) -- {_os.listdir(package)}")
            check(dock._foamcad_findings.rowCount() > 0,
                  "the refusal leaves the blocking findings on screen")
            check(any(w in dock._foamcad_status.text().lower() for w in ("refused", "not applied")),
                  f"the panel says the publish was refused "
                  f"({dock._foamcad_status.text()!r})")

            # The other branch. A gate that never opens proves nothing about
            # the gate, so name the whole boundary and the volume -- through
            # the Facade, the same way the Named Regions panel would -- and
            # publish for real from the panel.
            faces = [f"{pub_box.Name}.Face{i}" for i in range(2, 7)]
            _settled(commands.invoke("SEM.SURFACE.CREATE", name="Inlet", role="inlet",
                            members=[f"{pub_box.Name}.Face1"]))
            _settled(commands.invoke("SEM.SURFACE.CREATE", name="Housing wall", role="wall",
                            members=faces))
            _settled(commands.invoke("SEM.VOLUME.CREATE", name="Air", role="fluid_volume",
                            members=[pub_box.Name]))

            published = _published(publish_panel, dock)
            check(published is not None and published.succeeded,
                  f"the panel publishes a complete package "
                  f"({published.status.value if published else 'no result'})")
            written = sorted(_os.listdir(package))
            check(written == ["geometry.step", "geometry.stl", "manifest.json",
                              "package.json"],
                  f"one act wrote the whole package (17, 3.12): {written}")
            check(dock._foamcad_findings.rowCount() == 0,
                  "the findings table clears when the gate opens")
            # 17.2: the recorded deviation is an upper bound. The panel must
            # not present it as an achieved chordal error.
            status_text = dock._foamcad_status.text()
            check("at most" in status_text,
                  f"the tessellation is described as a bound, not an achieved "
                  f"tolerance ({status_text!r})")
            check("not measured" in status_text and "angular" in status_text,
                  f"the panel discloses the angular criterion that often binds "
                  f"first ({status_text!r})")

            # The dock carries no ingest/handoff controls or mapping table any more.
            from PySide import QtGui as _QtGui  # noqa: PLC0415
            labels = [b.text() for b in dock.findChildren(_QtGui.QPushButton)]
            check(not any(t in labels for t in ("Ingest mapping...", "Generate handoff")),
                  f"the Publish dock has no Ingest mapping / Generate handoff buttons ({labels})")
            check(not hasattr(dock, "_foamcad_mapping")
                  and not hasattr(publish_panel, "ingest_mapping")
                  and not hasattr(publish_panel, "generate_handoff"),
                  "the mapping table and its helpers are gone from the Publish panel")

            FoamApp.closeDocument(pub_doc.Name)
            FoamApp.setActiveDocument(document.Name)

        # The two enclosure shapes: driven for real, because a creates-
        # semantic command that only exists in a dict is not evidence.
        for command_name, expected_type in (
            ("FoamCAD_EnclosureCylinder", "Part::Cylinder"),
            ("FoamCAD_EnclosureSphere", "Part::Sphere"),
        ):
            before = set(document.Objects)
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(document.Name, box.Name)
            publish_family.COMMANDS[command_name]().Activated()
            options = _dock("FoamCADOptions")
            check(options is not None,
                  f"{command_name} exposes exact-entry enclosure options")
            if options is not None:
                typed = (
                    {"upstream": 41.0, "downstream": 52.0, "side": 33.0}
                    if command_name.endswith("Cylinder") else {"clearance": 29.0}
                )
                for name, value in typed.items():
                    options._foamcad_fields[name][0].setValue(value)
                options._foamcad_apply()
                wait_idle()
            document.recompute()
            created = [o for o in document.Objects if o not in before]
            check(len(created) == 1 and created[0].TypeId == expected_type,
                  f"{command_name} created one {expected_type} "
                  f"({[o.TypeId for o in created]})")
            if created and created[0].Shape is not None:
                # Containment is the point of a far field: the model must sit
                # inside it, or the obstacle pokes through the boundary.
                check(created[0].Shape.BoundBox.isInside(box.Shape.BoundBox),
                      f"{command_name}'s enclosure contains the model")

        # D9: the Custom Enclosure panel, driven for real: bounds give a box,
        # an existing solid gives a feature, a domain the model pokes through
        # is refused and creates nothing, Done is one undo step, Esc cancels.
        def custom_panel():
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(document.Name, box.Name)
            publish_family.COMMANDS["FoamCAD_EnclosureCustom"]().Activated()
            QtWidgets.QApplication.processEvents()
            options = _dock("FoamCADOptions")
            # BUG-3176: Source is remembered from the last Done (Existing solid below, or an earlier run), and the
            # walls are hidden and unused then; the bounds cases choose Bounds as a user would.
            if options is not None:
                source = options._foamcad_fields["source"][0]
                source.setCurrentIndex(source.findText("Bounds"))
            return options

        def set_length(options, name, value):
            options._foamcad_fields[name][0].setValue(value)

        before = set(document.Objects)
        options = custom_panel()
        check(options is not None, "Custom Enclosure opens an Options panel")
        if options is not None:
            fields = options._foamcad_fields
            check({"source", "xmin", "ymin", "zmin", "xmax", "ymax", "zmax", "solid",
                   "subtract_obstacles"} <= set(fields),
                  f"Custom Enclosure shows source, six walls, solid and subtract ({sorted(fields)})")
            check(fields["xmin"][0].value() < box.Shape.BoundBox.XMin
                  and fields["zmax"][0].value() > box.Shape.BoundBox.ZMax,
                  "the six walls are seeded outside the model box")
            check(fields["source"][0].count() >= 1, "Source offers Bounds")
            # Live preview shows the result without touching the document.
            # The preview runs in the background and reports in the panel's status line.
            def settled_status():
                for _wait in range(300):
                    QtWidgets.QApplication.processEvents()
                    text = options._foamcad_status.text()
                    if text and "Calculating" not in text and text != "preview:":
                        break
                    QtCore.QThread.msleep(50)
                return options._foamcad_status.text()

            options._foamcad_preview()
            text = settled_status()
            check(set(document.Objects) == before and "protrudes" not in text
                  and not text.startswith(("FAILED", "ROLLED_BACK", "CANCELLED", "refused")),
                  f"the live preview succeeds and changes nothing (panel says {text!r})")
            set_length(options, "xmax", 10.0)  # the model reaches x = 20
            options._foamcad_status.setText("")
            options._foamcad_preview()
            seq = []
            for _wait in range(100):  # BUG-3176: every status the panel shows for 5 s after the wall moved
                QtWidgets.QApplication.processEvents()
                if not seq or seq[-1] != options._foamcad_status.text()[:80]:
                    seq.append(options._foamcad_status.text()[:80])
                QtCore.QThread.msleep(50)
            check(not any(t.startswith("Preview — model unchanged") for t in seq),
                  f"no result of the walls before the change is shown after it (statuses {seq})")
            text = settled_status()
            check("protrudes" in text and set(document.Objects) == before,
                  f"the live preview shows the protrusion refusal (panel says {text!r}; sends "
                  f"{publish_family.enclosure_custom_params(options._foamcad_values())}, model "
                  f"{box.Shape.BoundBox})")
            options.request_cancel()
            QtWidgets.QApplication.processEvents()
            check(set(document.Objects) == before and not (_dock("FoamCADOptions") and _dock("FoamCADOptions").isVisible()),
                  "Esc/cancel closes the panel and creates nothing")

        options = custom_panel()
        undo_before = document.UndoCount
        if options is not None:
            options._foamcad_apply()
            wait_idle()
        document.recompute()
        created = [o for o in document.Objects if o not in before]
        check(len(created) == 1 and created[0].TypeId == "Part::Box"
              and created[0].Shape.BoundBox.isInside(box.Shape.BoundBox),
              f"Custom Enclosure from bounds creates one Part::Box that contains the model "
              f"({[o.TypeId for o in created]})")
        check(document.UndoCount == undo_before + 1,
              f"Done is one undo step ({undo_before} -> {document.UndoCount})")

        tunnel = document.addObject("Part::Box", "CustomTunnel")
        tunnel.Length = tunnel.Width = tunnel.Height = 300
        tunnel.Placement.Base = FoamApp.Vector(-100, -100, -100)
        document.recompute()
        before = set(document.Objects)
        options = custom_panel()
        if options is not None:
            source = options._foamcad_fields["source"][0]
            solid = options._foamcad_fields["solid"][0]
            check(source.findText("Existing solid") >= 0 and solid.findText("CustomTunnel") >= 0,
                  "Existing solid is offered, with the other solid in the chooser")
            check(solid.findText(box.Name) < 0, "the model itself is not offered as the enclosure")
            source.setCurrentIndex(source.findText("Existing solid"))
            solid.setCurrentIndex(solid.findText("CustomTunnel"))
            options._foamcad_apply()
            wait_idle()
        document.recompute()
        created = [o for o in document.Objects if o not in before]
        check(len(created) == 1 and created[0].TypeId == "Part::Feature"
              and abs(abs(created[0].Shape.Volume) - 300 ** 3) < 1e-3,
              f"Custom Enclosure from a solid creates one Part::Feature copy "
              f"({[o.TypeId for o in created]})")

        before = set(document.Objects)
        options = custom_panel()
        if options is not None:
            set_length(options, "xmax", 10.0)  # the model reaches x = 20
            options._foamcad_apply()
            wait_idle()
        document.recompute()
        check(set(document.Objects) == before,
              "a domain the model protrudes through is refused and creates nothing")
        if _dock("FoamCADOptions") is not None:
            _dock("FoamCADOptions")._foamcad_close()
    except Exception as exc:
        check(False, f"the Validate and Publish family drives without exception: {exc}")

    # D8: STL import with "Convert to solid (repair holes)" sends the file to
    # PREP.MESH_TO_SOLID. A 10 mm cube as ASCII STL, in a temp dir.
    try:
        import Gui.commands_document as documents

        corners = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
                   (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
        quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        facets = []
        for a_, b_, c_, d_ in quads:
            facets += [(a_, b_, c_), (a_, c_, d_)]
        with tempfile.TemporaryDirectory() as stl_dir:
            stl_path = str(Path(stl_dir) / "cube.stl")
            lines = ["solid cube"]
            for tri in facets:
                lines += ["facet normal 0 0 0", " outer loop"]
                lines += ["  vertex %g %g %g" % corners[i] for i in tri]
                lines += [" endloop", "endfacet"]
            lines.append("endsolid cube")
            Path(stl_path).write_text(chr(10).join(lines) + chr(10), encoding="ascii")

            QtGui_ = documents._qt()[1]
            original = QtGui_.QFileDialog.getOpenFileName
            # BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
            # calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
            os.environ.pop("FOAMCAD_MCP_INPUT", None)
            QtGui_.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (stl_path, ""))
            stl_doc = FoamApp.newDocument("GuiStlSolid")
            try:
                FoamApp.setActiveDocument(stl_doc.Name)
                # BUG-4915: the new document's scene is set up first; a form open before it applies a moment later
                until = time.monotonic() + 1.5
                while time.monotonic() < until:
                    QtWidgets.QApplication.processEvents()
                    time.sleep(0.02)
                documents.ImportStl().Activated()
                QtWidgets.QApplication.processEvents()
                options = _dock("FoamCADOptions")
                check(options is not None and "to_solid" in options._foamcad_fields,
                      "Import STL offers Convert to solid (repair holes)")
                if options is not None and "to_solid" in options._foamcad_fields:
                    options._foamcad_fields["to_solid"][0].setChecked(True)
                    check(not options._foamcad_fields["scale"][0].isEnabled(),
                          "the units correction is off while Convert to solid is on")
                    options._foamcad_apply()
                    wait_idle()
                stl_doc.recompute()
                solids = [o for o in stl_doc.Objects
                          if getattr(o, "Shape", None) is not None and o.Shape.Solids]
                check(len(solids) == 1 and solids[0].Shape.isValid()
                      and abs(abs(solids[0].Shape.Volume) - 1000.0) < 1e-3,
                      f"Convert to solid built one valid solid of the cube's volume "
                      f"({[(o.Name, o.TypeId) for o in stl_doc.Objects]})")
                if _dock("FoamCADOptions") is not None:
                    _dock("FoamCADOptions")._foamcad_close()
            finally:
                QtGui_.QFileDialog.getOpenFileName = original
                FoamApp.closeDocument(stl_doc.Name)
                FoamApp.setActiveDocument(document.Name)
    except Exception as exc:
        check(False, f"Import STL with Convert to solid drives without exception: {exc}")

    try:
        first = autosave.install_autosave()
        second = autosave.install_autosave()
        check(first is second, "autosave timer installation is idempotent")
        check(first.objectName() == "FoamCADRecoveryTimer", "autosave timer has a stable diagnostic name")
        check(first.isActive(), "autosave recovery timer is active")
    except Exception as exc:
        check(False, f"recovery timer installs without exception: {exc}")

    for name in ("FoamCADFeatureBrowser", "FoamCADCreationPanel", "FoamCADSectionEdit",
                 "FoamCADValidatePublish"):
        _close_dock(name)
    FoamApp.closeDocument(document.Name)
    print("=" * 72)
    if _failures:
        print(f"GUI WORKFLOW CHECK: FAILED ({len(_failures)})")
        return 1
    print("GUI WORKFLOW CHECK: ALL CHECKS PASSED")
    return 0


# Run when launched directly, and under both runners that execute a check as a
# non-__main__ module: the release runner's runpy wrapper (run_checks.py's
# _SINGLE_EXECUTION_WRAPPER) and the GUI evidence driver's exec, which both set
# __name__ to the file's stem. Without the second clause the exit never fired
# and the check exited 0 while reporting failures.
#
# `__spec__` is the discriminator because only the import system sets it. A
# plain import -- a sibling check reusing a helper, or a unit test using this
# file as a fixture -- therefore does not run the check, while both runners,
# which exec the source with no spec, do. Keying on sys.argv[0] instead is
# wrong: the GUI driver leaves argv[0] pointing at the FoamCAD host, so the
# check would silently do nothing there.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
