# SPDX-License-Identifier: LGPL-2.1-or-later
"""Is every control in the group the spec puts it in, in the spec's order?

Every other ribbon gate checks *counts* -- 47 groups exist, 272 buttons exist,
46 separators paint -- and `ribbon_chrome_probe` checks geometry. None of them
would notice a build that put the right number of buttons in the wrong groups,
or the right groups in the wrong sequence: it would pass every count and every
metric while presenting a ribbon nobody designed. The 2026-08-31 audit (R4
plan, section 9.14) found that hole and this probe closes it permanently.

What it asserts, walking the live widget tree page by page:

- the tab strip is ``TAB_ORDER``, exactly;
- on each page, the group widgets appear in the spec's group order;
- inside each group, the buttons appear in the layout's visual order -- large
  tiles first, then the small columns chunked ``ROWS`` to a stack -- and that
  order is the spec's, identity checked by the ``_foamcad_spec`` record each
  widget carries rather than by label text;
- every caption's text is its spec group's label;
- every button is realized at its specified size (large -> text-under-icon,
  small -> text-beside-icon at the small-row height);
- every button carries its spec's action name and has a live ``clicked(bool)``
  receiver;
- every ``ui:`` key in the spec reaches a branch of the *running* ``_custom``
  dispatch, read via ``inspect.getsource`` of the loaded module;
- anti-vacuity: the numbers of tabs, groups and buttons audited equal the
  spec's totals, so a walk that silently skipped a page cannot pass.

Run through the GUI evidence driver::

    python Distribution/gui_evidence.py --script Test/ribbon_grouping_probe.py
"""

from __future__ import annotations

import inspect

import FoamGui
from PySide6 import QtCore, QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def main() -> None:
    print("=" * 72)
    print("FoamCAD ribbon grouping probe -- built widget vs ribbon_spec, in order")
    print("=" * 72)

    from Gui import ribbon as ribbon_mod
    from Gui.ribbon import _SMALL_HEIGHT
    from Gui.ribbon_spec import RIBBON_SPEC, TAB_ORDER

    window = FoamGui.getMainWindow()
    window.resize(1920, 1080)
    window.show()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADRibbon")
    if not check(dock is not None, "ribbon dock exists"):
        raise SystemExit(1)
    tabs = dock.widget()

    # A QTabWidget lays out only the visible page; hidden pages otherwise
    # report pre-layout state and the walk below reads stale positions.
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        QtWidgets.QApplication.processEvents()

    labels = tuple(tabs.tabText(i) for i in range(tabs.count()))
    check(labels == TAB_ORDER, f"tab strip order == spec TAB_ORDER ({labels})")

    audited_tabs = audited_groups = audited_buttons = 0
    order_bad, member_bad, realize_bad, caption_bad = [], [], [], []
    wiring_bad, receiver_bad = [], []

    for tab in RIBBON_SPEC:
        page = tabs.findChild(QtWidgets.QWidget, "FoamCADRibbonPage_" + tab.label)
        if not check(page is not None, f"[{tab.label}] page exists"):
            continue
        audited_tabs += 1
        layout = page.layout()
        # The page layout in order: group widgets interleaved with rules.
        built_groups = []
        for i in range(layout.count()):
            w = layout.itemAt(i).widget()
            if w is not None and w.property("foamcadRibbonGroup"):
                built_groups.append(w)
        want = [g.label for g in tab.groups]
        got = [
            getattr(getattr(g, "_foamcad_caption", None), "text", lambda: "?")()
            for g in built_groups
        ]
        if got != want:
            order_bad.append(f"{tab.label}: built {got} != spec {want}")
        for spec_group, built in zip(tab.groups, built_groups):
            audited_groups += 1
            caption = getattr(built, "_foamcad_caption", None)
            if caption is None or caption.text() != spec_group.label:
                caption_bad.append(f"{tab.label}/{spec_group.label}")
            # Buttons inside this group, in visual (layout) order: the tools
            # row holds large tiles and small-column stacks; flatten both.
            tools = built.layout().itemAt(0).widget()
            trow = tools.layout()
            ordered = []
            for i in range(trow.count()):
                w = trow.itemAt(i).widget()
                if w is None:
                    continue
                if isinstance(w, QtWidgets.QToolButton):
                    ordered.append(w)
                else:
                    col = w.layout()
                    for j in range(col.count()):
                        cw = col.itemAt(j).widget()
                        if isinstance(cw, QtWidgets.QToolButton):
                            ordered.append(cw)
            expected_order = (
                [b for b in spec_group.buttons if b.large]
                + [b for b in spec_group.buttons if not b.large]
            )
            specs = [getattr(b, "_foamcad_spec", None) for b in ordered]
            if specs != expected_order:
                member_bad.append(
                    f"{tab.label}/{spec_group.label}: built "
                    f"{[getattr(s, 'label', '?') for s in specs]} != "
                    f"{[s.label for s in expected_order]}"
                )
            for w, spec in zip(ordered, specs):
                if spec is None:
                    continue
                audited_buttons += 1
                if spec.large:
                    ok = w.toolButtonStyle() == QtCore.Qt.ToolButtonTextUnderIcon
                else:
                    ok = (
                        w.toolButtonStyle() == QtCore.Qt.ToolButtonTextBesideIcon
                        and w.height() == _SMALL_HEIGHT
                    )
                if not ok:
                    realize_bad.append(f"{tab.label}/{spec_group.label}/{spec.label}")
                name = getattr(w, "_foamcad_action_name", None)
                if name != spec.action:
                    wiring_bad.append(
                        f"{spec.label}: carries {name!r} != spec {spec.action!r}"
                    )
                # `_button` connects `clicked` on every control; the signal's
                # true signature is clicked(bool) -- asking for "clicked()"
                # matches nothing and would call every wired button dead.
                if w.receivers(QtCore.SIGNAL("clicked(bool)")) < 1:
                    receiver_bad.append(f"{tab.label}/{spec.label}: no clicked() receiver")

    check(not order_bad, f"group order matches spec on every page ({order_bad[:3]})")
    check(not member_bad, f"button membership+order matches spec in every group ({member_bad[:2]})")
    check(not caption_bad, f"caption text == spec group label everywhere ({caption_bad[:5]})")
    check(not realize_bad, f"large/small realization matches spec.large ({realize_bad[:5]})")
    check(not wiring_bad, f"every button carries its spec action name ({wiring_bad[:3]})")
    check(not receiver_bad, f"every button's clicked() has a live receiver ({receiver_bad[:3]})")

    expected_groups = sum(len(t.groups) for t in RIBBON_SPEC)
    expected_buttons = sum(len(g.buttons) for t in RIBBON_SPEC for g in t.groups)
    check(audited_tabs == len(RIBBON_SPEC), f"audited all {len(RIBBON_SPEC)} tabs ({audited_tabs})")
    check(audited_groups == expected_groups, f"audited all {expected_groups} groups ({audited_groups})")
    check(audited_buttons == expected_buttons, f"audited all {expected_buttons} buttons ({audited_buttons})")

    # ui: dispatch completeness, measured against the running _custom source so
    # a key added to the spec without a handler fails here, not at click time.
    src = inspect.getsource(ribbon_mod._custom)
    ui_keys = sorted({
        b.action.partition(":")[2]
        for t in RIBBON_SPEC for g in t.groups for b in g.buttons
        if b.action.startswith("ui:")
    })
    unhandled = []
    for key in ui_keys:
        if f'"{key}"' in src or f"'{key}'" in src:
            continue
        prefix = key.split("-")[0]
        if f'"{prefix}-"' in src or f'startswith("{prefix}-")' in src:
            continue
        unhandled.append(key)
    check(not unhandled, f"all {len(ui_keys)} ui: keys reach a _custom branch ({unhandled})")

    print("=" * 72)
    if _failures:
        print(f"GROUPING PROBE: {len(_failures)} FAILURE(S)")
        for failure in _failures:
            print(f"  - {failure}")
        raise SystemExit(1)
    print(
        f"GROUPING PROBE: PASS -- {audited_tabs} tabs / {audited_groups} groups / "
        f"{audited_buttons} buttons verified in order, wired, correctly realized"
    )


main()
