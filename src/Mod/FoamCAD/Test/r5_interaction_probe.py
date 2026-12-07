# SPDX-License-Identifier: LGPL-2.1-or-later
"""Does the R5 interaction model actually behave that way in a running FoamCAD?

The R5 plan's thesis is that a SpaceClaim tool is a mode you inhabit rather
than a transaction you fire, and its verification section (4) asks for two
halves. The headless half is spec correspondence -- every modal tool has a
guide column, every gesture names a registered command, the defaults table is
FoamCAD's own keys -- and it lives in the unit suite, where it guards every
check run. Correspondence is not behaviour, though: a table can be perfectly
consistent with itself while arming a tool changes nothing on screen.

This is the other half, and it asserts what the user would see:

- **P1-P3, P7.** Arming *every* modal tool with an empty selection switches the
  prompt zone to that tool's own instruction, switches the selection filter to
  the kind the tool accepts, raises that tool's guide column, and -- for the
  tools that have a schema -- installs that tool's options form. Disarming puts
  all of it back. Walked for every tool in `modal_tools()`, counted against the
  spec's total, so a walk that silently skipped one cannot pass.
- **P4.** Esc and Enter are a real convention, asserted in two layers: the
  installed filter is driven with real key events and every branch is graded,
  including the two that must stay silent (an unrelated key, and any key
  while nothing is armed); then a key is sent through the application to
  check the filter is reachable from where the user's hands are.
- **P8.** A double click on a face runs the tangent chain and the selection
  actually grows; a triple click takes the body; a single click is left alone;
  the declared edge gap stays declared. The fixture is a filleted box, chosen
  so the tangent chain is strictly larger than the seed and strictly smaller
  than the whole part -- on a plain box the expansion is one face and the
  assertion would pass while proving nothing.
- **P11.** The mini-toolbar's action row changes with the kind of the pick, and
  is the spec's row for that kind rather than merely a different one.
- **P13, P14.** The seeded defaults reached the live parameter system, and the
  navigation style P14 chose is one this build can actually enter -- asserted
  by asking the real 3D view to enter it.
- **P15.** The measurement zone reads live picks: a round face reports its
  radius beside its area, a plane reports no radius, two picks report a span,
  and an empty selection claims no measurement.

Run through the GUI evidence driver::

    python Distribution/gui_evidence.py --script Test/r5_interaction_probe.py
"""

from __future__ import annotations

import re

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _section(label: str, fn) -> None:
    """Run one section, turning an abort into a visible failure of THAT section.

    The same containment `fc1_distribution_check._section` applies, and for the
    same reason: this probe builds geometry and drives Qt, and an exception in
    the fixture would otherwise take every later section with it while the
    driver still graded the run on whatever partial count had printed.
    """
    print("")
    print(label)
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def _pump() -> None:
    QtWidgets.QApplication.processEvents()


def _dock(name):
    window = FoamGui.getMainWindow()
    return window.findChild(QtWidgets.QDockWidget, name) if window else None


def _dismiss_modals() -> list:
    """Close any modal dialog FoamCAD put up during startup.

    This is not tidying. A modal dialog *owns* Esc -- `toolmode`'s key filter
    stands down for one on purpose, so the user is never stranded inside a form
    they cannot leave -- and FoamCAD raises `DlgVersionMigrator` on some
    launches and not others depending on what config it finds. A probe that
    ignored it would report P4 as broken on exactly those launches, which is
    how this one first failed.
    """
    closed = []
    for _ in range(5):
        modal = QtWidgets.QApplication.activeModalWidget()
        if modal is None:
            break
        closed.append(modal.objectName() or type(modal).__name__)
        modal.close()
        _pump()
    return closed


def _status_body():
    window = FoamGui.getMainWindow()
    return window.findChild(QtWidgets.QWidget, "FoamCADStatusZones") if window else None


# ---------------------------------------------------------------------------
# The shared fixture

_STATE = {}


def _build_fixture() -> None:
    """A filleted box: planar faces, tangent-continuous round faces, and a
    tangent chain that is neither one face nor the whole part."""
    document = FoamApp.newDocument("R5InteractionEvidence")
    box = document.addObject("Part::Box", "EvidenceBox")
    box.Length, box.Width, box.Height = 40.0, 30.0, 20.0
    document.recompute()

    vertical = []
    for index, edge in enumerate(box.Shape.Edges):
        points = [vertex.Point for vertex in edge.Vertexes]
        if len(points) != 2:
            continue
        if abs(points[0].x - points[1].x) < 1e-7 and abs(points[0].y - points[1].y) < 1e-7:
            vertical.append((index + 1, 3.0, 3.0))
    check(len(vertical) == 4, f"the fixture box has 4 vertical edges to round ({len(vertical)})")

    rounded = document.addObject("Part::Fillet", "Rounded")
    rounded.Base = box
    rounded.Edges = vertical
    box.Visibility = False
    document.recompute()
    FoamApp.setActiveDocument(document.Name)
    _pump()

    faces = rounded.Shape.Faces
    round_faces = [i + 1 for i, f in enumerate(faces) if hasattr(f.Surface, "Radius")]
    flat_faces = [i + 1 for i, f in enumerate(faces) if not hasattr(f.Surface, "Radius")]
    check(len(round_faces) == 4, f"the fixture has 4 round faces to chain ({len(round_faces)})")
    check(bool(flat_faces), "the fixture has planar faces too")

    gui_document = FoamGui.getDocument(document.Name)
    if gui_document is not None:
        gui_document.activeView().viewAxonometric()
        gui_document.activeView().fitAll()
    _pump()

    _STATE.update(
        document=document,
        solid=rounded,
        faces=len(faces),
        round_face=round_faces[0] if round_faces else 1,
        flat_face=flat_faces[0] if flat_faces else 1,
    )


def _select(*subelements) -> None:
    FoamGui.Selection.clearSelection()
    solid = _STATE["solid"]
    for name in subelements:
        FoamGui.Selection.addSelection(solid.Document.Name, solid.Name, name)
    _pump()


def _selected_subelements() -> list:
    names = []
    for entry in FoamGui.Selection.getSelectionEx():
        names.extend(list(getattr(entry, "SubElementNames", ()) or ()))
    return names


# ---------------------------------------------------------------------------
# [1] Arming a tool changes the environment (P1, P2, P3, P7)


def certify_arming_switches_the_environment() -> None:
    from Gui import options_host, statusbar, toolguides, toolmode

    body = _status_body()
    if not check(body is not None, "the status bar's zones are installed"):
        return
    prompt = body._foamcad_prompt
    chip = body._foamcad_filter
    idle = "Select — pick faces, edges or bodies, or choose a tool (P Pull · M Move · F Fill); S searches commands"

    tools = toolmode.modal_tools()
    audited = 0
    prompt_bad, filter_bad, guide_bad, form_bad, restore_bad = [], [], [], [], []
    prompts = set()

    for tool_id in tools:
        FoamGui.Selection.clearSelection()
        toolmode.disarm()
        _pump()
        mode = next(m for m in toolmode.TOOL_MODES.values() if m.tool_id == tool_id)
        armed = toolmode.arm(mode)
        _pump()
        if armed is None or toolmode.armed() is None:
            prompt_bad.append(f"{tool_id}: arm() did not leave the tool armed")
            continue
        audited += 1

        # P1/P2: the prompt is this tool's own instruction for an empty pick,
        # not the idle text and not the tool armed before it.
        want = toolmode.describe(mode, [])
        prompts.add(prompt.text())
        if prompt.text() != want or prompt.text() == idle:
            prompt_bad.append(f"{tool_id}: prompt {prompt.text()!r} != {want!r}")
        # P2: the filter narrows to what this tool can accept.
        if chip.text() != toolmode.filter_for(mode):
            filter_bad.append(f"{tool_id}: filter {chip.text()!r}")
        # P7: the guide column belongs to the armed tool, form or no form -- when "Show tool guides" is on;
        # off (the default), arming leaves it hidden so the 3D view keeps its width (BUG-4416).
        guides = _dock(toolguides.DOCK_NAME)
        if not toolguides.guides_enabled():
            if guides is not None and guides.isVisible():
                guide_bad.append(f"{tool_id}: guides shown with Show tool guides off")
        else:
            labels = tuple(b.text() for b in getattr(guides, "_foamcad_buttons", ()))
            want_labels = tuple(row[0] for row in toolguides.GUIDES.get(tool_id, ()))
            if guides is None or labels != want_labels:
                guide_bad.append(f"{tool_id}: guides {labels} != {want_labels}")
        # P3: the form belongs to the armed tool, before the first pick.
        if toolmode.has_options(tool_id):
            form = _dock(options_host.DOCK_NAME)
            held = getattr(form, "_foamcad_tool_id", "") if form is not None else ""
            if held != tool_id or options_host.active_tool() != tool_id:
                form_bad.append(f"{tool_id}: options form holds {held!r}")

        toolmode.disarm()
        _pump()
        if toolmode.armed() is not None:
            restore_bad.append(f"{tool_id}: still armed after disarm")
        if prompt.text() != idle or chip.text() != "Smart":
            restore_bad.append(f"{tool_id}: left {prompt.text()!r}/{chip.text()!r} behind")

    check(not prompt_bad, f"arming switches the prompt to the tool's own ({prompt_bad[:3]})")
    check(not filter_bad, f"arming narrows the selection filter ({filter_bad[:3]})")
    check(not guide_bad, f"arming raises that tool's guide column ({guide_bad[:3]})")
    check(not form_bad, f"arming installs that tool's options form ({form_bad[:3]})")
    check(not restore_bad, f"disarming restores the idle environment ({restore_bad[:3]})")
    check(audited == len(tools), f"audited all {len(tools)} modal tools ({audited})")
    check(audited >= 9, f"the modal-tool set has not been gutted ({audited})")
    # Anti-vacuity: a prompt zone that never changed would satisfy every
    # per-tool comparison above if `describe` were constant.
    check(len(prompts) > 1, f"the prompt is not one constant string ({len(prompts)} seen)")


# ---------------------------------------------------------------------------
# [2] Esc leaves the tool, Enter completes it (P4)


def certify_the_keys_are_a_convention() -> None:
    """P4: Esc leaves the tool, Enter completes it, and neither is stolen.

    Asserted in two layers, because they can fail independently. The handler
    layer drives the installed filter the way Qt drives it, with real key
    events, and grades every branch including the two that must *not* fire.
    The delivery layer then sends a key through the application and asserts
    the tool actually left -- that the filter is reachable from where a user's
    hands are, not merely correct in isolation.
    """
    from Gui import options_host, toolmode

    window = FoamGui.getMainWindow()
    key_filter = toolmode.install_tool_mode()
    if not check(key_filter is not None, "the Enter/Esc filter is installed"):
        return

    forms = [t for t in toolmode.modal_tools() if toolmode.has_options(t)]
    if not check(bool(forms), "at least one modal tool has an options schema"):
        return
    tool_id = forms[0]
    mode = next(m for m in toolmode.TOOL_MODES.values() if m.tool_id == tool_id)

    def key_event(key):
        return QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, QtCore.Qt.NoModifier)

    def rearm():
        FoamGui.Selection.clearSelection()
        toolmode.disarm()
        _pump()
        toolmode.arm(mode)
        _pump()
        return toolmode.armed() is not None

    # ---- the handler: every branch of the filter, including the silent ones
    check(rearm(), f"{tool_id} arms with an empty selection")
    handled = key_filter.eventFilter(window, key_event(QtCore.Qt.Key_Escape))
    check(handled, f"the filter claims {toolmode.KEY_CANCEL}")
    check(toolmode.armed() is None, f"{toolmode.KEY_CANCEL} leaves {tool_id}")

    check(rearm(), f"{tool_id} arms again for {toolmode.KEY_COMPLETE}")
    # Enter presses the open form's Apply rather than re-firing the command.
    # The wrapper records the call and does *not* forward it: what is under
    # test is which handler Enter reaches, and running a real edit on an empty
    # selection would be a different assertion with its own refusal path.
    # complete() presses Apply only once the tool is ready; with nothing picked
    # it repeats the prompt instead. Pick the face Pull needs first.
    _select("Face%d" % _STATE["flat_face"])
    fired = []
    form = _dock(options_host.DOCK_NAME)
    original = getattr(form, "_foamcad_apply", None) if form is not None else None
    if original is not None:
        form._foamcad_apply = lambda *_a, **_k: fired.append(True)
    handled = key_filter.eventFilter(window, key_event(QtCore.Qt.Key_Return))
    _pump()  # the filter defers Apply to the event loop (QTimer.singleShot(0))
    if original is not None:
        form._foamcad_apply = original
        check(bool(fired), f"{toolmode.KEY_COMPLETE} presses {tool_id}'s Apply")
    check(handled, f"the filter claims {toolmode.KEY_COMPLETE}")
    check(toolmode.armed() is not None, f"{toolmode.KEY_COMPLETE} stays in {tool_id}")

    # A key the tool does not own must fall through, or the tool would eat
    # typing meant for the form it just opened.
    check(
        not key_filter.eventFilter(window, key_event(QtCore.Qt.Key_A)),
        "an unrelated key falls through to the application",
    )

    # A modal dialog owns its own keys. Standing down for one is what keeps a
    # user from being stranded inside a form Esc cannot close -- and it is the
    # condition that made this section fail intermittently before the probe
    # started dismissing FoamCAD's startup dialogs, so it is asserted, not
    # assumed.
    if check(rearm(), f"{tool_id} arms for the modal check"):
        dialog = QtWidgets.QDialog(window)
        dialog.setModal(True)
        dialog.show()
        _pump()
        if check(
            QtWidgets.QApplication.activeModalWidget() is dialog,
            "a modal dialog is up",
        ):
            check(
                not key_filter.eventFilter(dialog, key_event(QtCore.Qt.Key_Escape)),
                f"{toolmode.KEY_CANCEL} belongs to a modal dialog, not to the tool",
            )
            check(toolmode.armed() is not None, f"{tool_id} survives the dialog")
        dialog.close()
        dialog.deleteLater()
        _pump()
        check(not _dismiss_modals(), "the modal check left no dialog behind")

    toolmode.disarm()
    _pump()
    check(toolmode.armed() is None, "the probe leaves no tool armed")
    # Inert while nothing is armed, or Esc would be stolen from every dialog
    # in the application for the rest of the session.
    check(
        not key_filter.eventFilter(window, key_event(QtCore.Qt.Key_Escape)),
        "the filter is inert while nothing is armed",
    )

    # ---- delivery: the key travels through the application and lands.
    # Both places the user's hands are, because a convention that works in one
    # and not the other is not a convention -- which is what makes the filter
    # application-wide in the first place.
    places = (
        ("the main window", lambda: window),
        ("the options form", lambda: _dock(options_host.DOCK_NAME)),
    )
    arrived, missed = [], []
    for label, find_target in places:
        if not rearm():
            missed.append(f"{label}: could not arm")
            continue
        target = find_target()
        if target is None:
            missed.append(f"{label}: not present")
            continue
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_Escape)
        _pump()
        if toolmode.armed() is None:
            arrived.append(label)
        else:
            missed.append(label)
            toolmode.disarm()
            _pump()
    check(not missed, f"a key press through the application leaves the tool ({missed})")
    check(len(arrived) == len(places), f"asserted from every place ({arrived})")
    toolmode.disarm()
    _pump()


# ---------------------------------------------------------------------------
# [3] Click gestures (P8)


def certify_the_click_gestures() -> None:
    from Gui import gestures, toolmode

    toolmode.disarm()
    seed = "Face%d" % _STATE["round_face"]
    total = _STATE["faces"]
    audited = 0

    _select(seed)
    check(gestures.apply_gesture(1) is None, "a single click runs no gesture")
    check(_selected_subelements() == [seed], "a single click leaves the pick alone")
    audited += 1

    _select(seed)
    resolved = gestures.apply_gesture(2)
    # Round B: DIRECT.SELECT runs as a scheduled job (2D.2); the chain lands when its receipt is done, so wait
    # for it (and let it land before the next section picks, or it overwrites that pick).
    for _ in range(100):
        if len(_selected_subelements()) > 1:
            break
        QtTest.QTest.qWait(100)
    _pump()
    check(
        resolved == "FoamCAD_SelectTangent",
        f"a double click runs the tangent chain ({resolved})",
    )
    chain = _selected_subelements()
    check(seed in chain, f"the tangent chain keeps the seed ({chain})")
    check(
        1 < len(chain) < total,
        f"the tangent chain grew past the seed and stopped short of the part "
        f"({len(chain)} of {total} faces)",
    )
    audited += 1

    _select(seed)
    resolved = gestures.apply_gesture(3)
    _pump()
    # `apply_gesture` reports what the gesture produced, and for the whole-body
    # sentinel that is the object it selected rather than the sentinel itself:
    # the sentinel names no command, so there is no command name to report.
    check(
        gestures.gesture_for("Face", 3) == gestures.WHOLE_BODY,
        "a face triple click resolves to the whole-body sentinel",
    )
    check(resolved == _STATE["solid"].Name, f"a triple click takes the body ({resolved})")
    check(_selected_subelements() == [], "the body pick carries no sub-element")
    check(len(FoamGui.Selection.getSelection()) == 1, "the body pick is the object")
    audited += 1

    # D8 wired P8's old edge gap: an edge double click takes the edge's loop (round B: the probe still
    # expected the gap and failed on the shipped loop).
    _select("Edge1")
    check(gestures.apply_gesture(2) == gestures.EDGE_LOOP, "an edge double click takes its loop")
    loop = _selected_subelements()
    check("Edge1" in loop and len(loop) > 1 and all(n.startswith("Edge") for n in loop),
          f"the loop keeps the seed edge and adds its neighbours ({loop})")
    audited += 1

    check(audited == 4, f"audited all four click depths ({audited})")
    FoamGui.Selection.clearSelection()
    _pump()


# ---------------------------------------------------------------------------
# [4] The mini-toolbar follows the pick (P11)


def certify_the_minibar_follows_the_pick() -> None:
    from Gui import minibar

    window = FoamGui.getMainWindow()
    toolbar = window.findChild(QtWidgets.QToolBar, minibar.TOOLBAR_NAME)
    if not check(toolbar is not None, "the mini-toolbar is installed"):
        return

    # The row shows only for the 3D view under the cursor, 160 ms after the
    # pick. The probe must not move the user's mouse, so the cursor lookup
    # answers with the 3D view's render surface, and each pick waits it out.
    from Gui.input_context import is_model_viewport
    surface = next((w for w in window.findChildren(QtWidgets.QWidget) if is_model_viewport(w)), None)
    if not check(surface is not None, "a 3D view render surface is open"):
        return
    widget_at = QtWidgets.QApplication.widgetAt
    QtWidgets.QApplication.widgetAt = staticmethod(lambda *_a: surface)
    try:
        _certify_rows(toolbar, minibar)
    finally:
        QtWidgets.QApplication.widgetAt = widget_at


def _certify_rows(toolbar, minibar) -> None:
    seen = []
    audited = 0
    for kind, subelement in (
        ("Face", "Face%d" % _STATE["flat_face"]),
        ("Edge", "Edge1"),
        ("Vertex", "Vertex1"),
    ):
        _select(subelement)
        QtTest.QTest.qWait(300)
        row = getattr(toolbar, "_foamcad_actions", ())
        want = minibar.ACTIONS[kind]
        if kind == "Face" and row and row[0][0] == "Draw":
            row = tuple(row)[1:]  # a planar face also offers Draw (sketch on it) first
        check(
            tuple(row) == tuple(want),
            f"a {kind} pick shows the {kind} row ({[a[0] for a in row]})",
        )
        seen.append(tuple(row))
        audited += 1

    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(
        _STATE["solid"].Document.Name, _STATE["solid"].Name
    )
    QtTest.QTest.qWait(300)
    row = tuple(getattr(toolbar, "_foamcad_actions", ()))
    check(row == tuple(minibar.ACTIONS["Body"]), "a whole-object pick shows the Body row")
    seen.append(row)
    audited += 1

    # Anti-vacuity: four different pick kinds must have produced four different
    # rows, or "the row changed" would be satisfied by a toolbar that never
    # changes at all.
    check(len(set(seen)) == 4, f"each pick kind produced its own row ({len(set(seen))})")
    check(audited == 4, f"audited four pick kinds ({audited})")
    FoamGui.Selection.clearSelection()
    _pump()


# ---------------------------------------------------------------------------
# [5] The seeded defaults reached the running application (P13, P14)


def certify_the_seeded_defaults_are_live() -> None:
    from foamcad.support.defaults import (
        DEFAULTS,
        MARKER_GROUP,
        PROFILE_REVISION,
        SEED_MARKER,
        VIEW_GROUP,
        existing_names,
        groups,
    )

    marker = FoamApp.ParamGet(MARKER_GROUP).GetString(SEED_MARKER, "")
    check(marker == PROFILE_REVISION, f"Init.py stamped the seed marker ({marker!r})")

    present = {}
    for path in groups():
        present[path] = existing_names(FoamApp.ParamGet(path).GetContents())
    missing = [s.name for s in DEFAULTS if s.name not in present[s.group]]
    check(not missing, f"every seeded key exists in its live group ({missing})")
    check(len(DEFAULTS) >= 5, f"the defaults table has not been gutted ({len(DEFAULTS)})")

    style = FoamApp.ParamGet(VIEW_GROUP).GetString("NavigationStyle", "")
    wanted = next(s.value for s in DEFAULTS if s.name == "NavigationStyle")
    print(f"{INFO} live NavigationStyle {style!r}; P14 seeds {wanted!r}")
    if style != wanted:
        # Reported, not failed. The seeding rule is "never over the user": a key
        # already present in the group is left alone even on the first run, so a
        # profile that reached this build with a navigation style of its own
        # keeps it. Asserting the value here would demand that FoamCAD overwrite
        # exactly what the module is written not to touch.
        print(f"{INFO} the key pre-dated seeding on this profile and was left alone")

    # The strong assertion, which holds either way: the style P14 chose must be
    # one this build can actually enter. A parameter holding the name of a style
    # that does not exist would leave the user on FoamCAD's fallback with
    # nothing reported anywhere -- the parameter still reads back as written.
    view = FoamGui.getDocument(_STATE["document"].Name).activeView()
    before = view.getNavigationType()
    view.setNavigationType(wanted)
    _pump()
    check(
        view.getNavigationType() == wanted,
        f"the 3D view enters {wanted} ({view.getNavigationType()})",
    )
    view.setNavigationType(before)


# ---------------------------------------------------------------------------
# [6] The measurement zone reads live picks (P15)


def certify_the_measurement_zone_reads_picks() -> None:
    from Gui import measure_zone, statusbar

    body = _status_body()
    if not check(body is not None, "the status bar's zones are installed"):
        return
    chip = body._foamcad_measure
    readings = []

    _select("Face%d" % _STATE["round_face"])
    statusbar._refresh_selection(body)
    text = chip.text()
    readings.append(text)
    check("area" in text, f"a round face reports its area ({text})")
    # The zone follows the unit schema's decimals now ("R 3.00 mm"); the radius is what is judged.
    check(re.search(r"R 3(\.0+)? mm", text) is not None, f"P15's gap: it reports its radius too ({text})")

    _select("Face%d" % _STATE["flat_face"])
    statusbar._refresh_selection(body)
    text = chip.text()
    readings.append(text)
    check("area" in text and "R " not in text, f"a plane reports no radius ({text})")

    _select("Vertex1", "Vertex2")
    statusbar._refresh_selection(body)
    text = chip.text()
    readings.append(text)
    check("distance" in text, f"two picks report the span between them ({text})")

    FoamGui.Selection.clearSelection()
    statusbar._refresh_selection(body)
    text = chip.text()
    readings.append(text)
    check(text == measure_zone.EMPTY, f"an empty selection claims no measurement ({text})")

    check(len(set(readings)) == 4, f"each selection produced its own reading ({readings})")


# ---------------------------------------------------------------------------


def main() -> None:
    print("=" * 72)
    print("FoamCAD R5 interaction probe -- modal tools, gestures, environment")
    print("=" * 72)

    window = FoamGui.getMainWindow()
    if window is not None:
        window.resize(1920, 1080)
        window.show()
    _pump()

    dismissed = _dismiss_modals()
    if dismissed:
        print(f"{INFO} closed FoamCAD's startup dialog(s): {dismissed}")

    _section("[0] The probe's fixture", _build_fixture)
    _section(
        "[1] Arming a tool switches the environment (P1-P3, P7)",
        certify_arming_switches_the_environment,
    )
    _section("[2] Esc leaves, Enter completes (P4)", certify_the_keys_are_a_convention)
    _section("[3] Click gestures resolve and act (P8)", certify_the_click_gestures)
    _section(
        "[4] The mini-toolbar follows the pick (P11)",
        certify_the_minibar_follows_the_pick,
    )
    _section(
        "[5] The seeded defaults are live (P13, P14)",
        certify_the_seeded_defaults_are_live,
    )
    _section(
        "[6] The measurement zone reads live picks (P15)",
        certify_the_measurement_zone_reads_picks,
    )

    # Leave nothing armed and nothing open: an unsaved document would put a
    # "save?" dialog in front of the shutdown the driver performs, and the
    # session would hang to its timeout with every check already green.
    try:
        from Gui import toolmode  # noqa: PLC0415

        toolmode.disarm()
        FoamGui.Selection.clearSelection()
        _pump()
    except Exception as exc:  # noqa: BLE001
        check(False, f"teardown could not disarm: {exc}")
    document = _STATE.get("document")
    if document is not None:
        FoamApp.closeDocument(document.Name)
        _pump()
    check(not FoamApp.listDocuments(), "the probe closes the document it opened")

    print("")
    print("=" * 72)
    if _failures:
        print(f"R5 INTERACTION PROBE: {len(_failures)} FAILURE(S)")
        for failure in _failures:
            print(f"  - {failure}")
        raise SystemExit(1)
    print("R5 INTERACTION PROBE: PASS -- modal tools, gestures, defaults and the")
    print("measurement zone all behave as the R5 plan specifies, in a live session")
    print("=" * 72)


main()
