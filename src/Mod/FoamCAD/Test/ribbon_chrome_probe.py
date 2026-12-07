# SPDX-License-Identifier: LGPL-2.1-or-later
"""Does the built ribbon actually look like the drawing that was approved?

`build_mockup.py` derives the review page from `ribbon_spec.py`, so the two can
never disagree about *what* the ribbon contains. Nothing tied them on how it is
drawn, and that is where they came apart: the mockup specifies

    .tbtn{width:56px}  .ic{26px}          -- a large tile
    .sbtn{height:32px} .sbtn .ic{16px}    -- a small row, icon beside the label
    .rgroup + .rgroup{border-left:1px solid var(--line-soft)}
    .ribbonbody{background:var(--panel2)} over .tabstrip{background:var(--chrome)}

while the shell drew every control -- large and small alike -- as a 62x48
text-under-icon tile on a single flat surface. A group three rows deep stood
150px tall, a large button spanning those rows floated in the middle of them,
and the reviewer's drawing showed none of it.

So this asks the running application for the numbers, and it samples pixels
rather than trusting the widget tree: three of the four chrome defects it now
guards were invisible to geometry alone. The separators occupied 3px each and
painted *nothing* -- Qt stops honouring a QFrame's line shape once a stylesheet
ancestor exists -- and a background set on `QTabWidget::pane` never reached the
screen because the page widget covers it. Both looked correct in every
structural assertion and were wrong on screen.

Run through the GUI evidence driver::

    python Distribution/gui_evidence.py --script Test/ribbon_chrome_probe.py
"""

from __future__ import annotations

import time

import FoamGui
from PySide6 import QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
DETAIL = "     ->"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}", flush=True)
    if not condition:
        _failures.append(description)
    return condition


def _shown(page):
    """The page a tab presents. Design is a stack of the full layout and the
    compact one (`layout_context` picks); only the selected one is on screen,
    and counting both doubles its controls, widths and group rules."""
    if isinstance(page, QtWidgets.QStackedWidget):
        return page.currentWidget()
    return page


def main() -> None:
    print("=" * 72)
    print("FoamCAD ribbon chrome probe -- built widget against the approved drawing")
    print("=" * 72)

    from Gui.ribbon import _LARGE_ICON, _SMALL_HEIGHT, _SMALL_ICON, ROWS
    from Gui.ribbon_spec import RIBBON_SPEC

    window = FoamGui.getMainWindow()
    window.resize(1920, 1080)
    window.show()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADRibbon")
    if dock is None:
        check(False, "the ribbon dock exists")
        raise SystemExit(1)
    tabs = dock.widget()

    # A QTabWidget lays out only the visible page. Without this every hidden
    # tab reports its pre-layout size and the whole probe passes on numbers
    # that were never on screen.
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        QtWidgets.QApplication.processEvents()

    # The specification is the full layout; the compact Design page is an
    # alternative presentation of the same controls, so it is excluded here.
    compact = window.findChild(QtWidgets.QWidget, "FoamCADRibbonPage_DesignCompact")
    buttons = [
        widget for widget in window.findChildren(QtWidgets.QToolButton)
        if getattr(widget, "_foamcad_spec", None) is not None
        and (compact is None or not compact.isAncestorOf(widget))
    ]
    expected = sum(len(group.buttons) for tab in RIBBON_SPEC for group in tab.groups)
    check(len(buttons) == expected,
          f"every specified control was built and carries its spec ({len(buttons)}/{expected})")

    # ---- button metrics ---------------------------------------------------
    # Keyed on the spec the widget carries, never on its action name: nine
    # commands are surfaced twice and one of those pairs differs in size, so
    # keying by name attributes the wrong record to both halves of the pair.
    off = []
    for button in buttons:
        spec = button._foamcad_spec
        icon, size = button.iconSize().width(), button.size()
        if spec.large:
            if icon != _LARGE_ICON:
                off.append(f"large {spec.label}: {icon}px glyph, drawing says {_LARGE_ICON}")
            # Not "is it tall enough" -- that was the original assertion, and it
            # would have passed the defect it was meant to catch. A tile
            # stretched past what its glyph and label need is one Qt draws with
            # the icon at the top, the label at the bottom and a gap through the
            # middle, because `TextUnderIcon` halves a tall rect rather than
            # packing to the top as the drawing does.
            slack = size.height() - button.sizeHint().height()
            if slack > 2:
                off.append(f"large {spec.label}: {slack}px taller than its content, "
                           f"which splits the glyph from the label")
        else:
            if icon != _SMALL_ICON:
                off.append(f"small {spec.label}: {icon}px glyph, drawing says {_SMALL_ICON}")
            if size.height() != _SMALL_HEIGHT:
                off.append(f"small {spec.label}: {size.height()}px tall, drawing says {_SMALL_HEIGHT}")
    for item in off[:12]:
        print(f"{DETAIL} {item}")
    check(not off, f"every control matches the drawing's metrics ({len(off)} off-metric)")

    # ---- the ribbon fits, and keeps one height across every tab -----------
    overflow, heights = [], set()
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        QtWidgets.QApplication.processEvents()
        page = _shown(tabs.widget(index))
        heights.add(tabs.widget(index).height())
        groups = [
            widget for widget in page.findChildren(QtWidgets.QWidget)
            if widget.objectName().startswith("FoamCADRibbonGroup_")
        ]
        need = sum(g.sizeHint().width() for g in groups) + max(0, len(groups) - 1) + 16
        if need > 1600:
            overflow.append(f"{tabs.tabText(index)} needs {need}px")
    for item in overflow:
        print(f"{DETAIL} {item}")
    check(not overflow, f"every tab fits a 1600px window ({len(overflow)} overflow)")
    check(len(heights) <= 2,
          f"the ribbon keeps one height across all tabs ({sorted(heights)})")

    # ---- Standard mode presents the ribbon *instead of* toolbars ----------
    # Checked after the tab sweep above, because it is workbench activation
    # that makes FoamCAD's ToolBarManager put a row back; and with the sync
    # timer given time to run, so this tests the mechanism rather than a call
    # this probe made itself.
    from Gui.ribbon import QAT_NAME, _mode

    deadline = time.time() + 1.5
    while time.time() < deadline:
        QtWidgets.QApplication.processEvents()

    if _mode() == "standard":
        stray = sorted(
            toolbar.windowTitle() or toolbar.objectName()
            for toolbar in window.findChildren(QtWidgets.QToolBar)
            if toolbar.isVisible()
            and toolbar.objectName() != QAT_NAME
            and any(not action.isSeparator() for action in toolbar.actions())
        )
        check(not stray, f"Standard mode shows no workbench toolbar ({stray})")
    else:
        print(f"{INFO} mode is {_mode()}; native toolbars are expected")

    # ---- chrome, sampled from the pixels ----------------------------------
    for index in range(tabs.count()):
        if tabs.tabText(index) == "Design":
            tabs.setCurrentIndex(index)
            break
    QtWidgets.QApplication.processEvents()
    shot = dock.grab().toImage()
    bar = tabs.tabBar()
    page = _shown(tabs.currentWidget())

    # Tab rectangles are in the tab bar's coordinates; the shot is the dock's.
    def at(rect, dx, dy):
        point = bar.mapTo(dock, rect.topLeft())
        return shot.pixelColor(point.x() + dx, point.y() + dy)

    last = bar.tabRect(bar.count() - 1)
    strip = at(last, last.width() + 40, last.height() // 2)
    body = shot.pixelColor(shot.width() - 60, bar.height() + page.height() // 2)
    print(f"{INFO} tab strip {strip.name()} / ribbon body {body.name()}")
    check(strip.name() != body.name(),
          f"the ribbon body is shaded apart from the tab strip ({strip.name()} vs {body.name()})")

    separators = sorted(
        (widget for widget in page.findChildren(QtWidgets.QFrame)
         if widget.objectName() == "FoamCADRibbonSeparator"),
        key=lambda widget: widget.x(),
    )
    blank = []
    for separator in separators:
        origin = separator.mapTo(dock, separator.rect().topLeft())
        colour = shot.pixelColor(origin.x() + separator.width() // 2,
                                 origin.y() + separator.height() // 2)
        if colour.name() == body.name():
            blank.append(separator.x())
    check(not blank,
          f"every group rule is actually painted ({len(separators) - len(blank)}"
          f"/{len(separators)} visible)")

    selected = bar.tabRect(bar.currentIndex())
    fill = at(selected, 4, selected.height() - 3)
    check(fill.name() == body.name(),
          f"the selected tab merges into its own page ({fill.name()} vs {body.name()})")

    if _failures:
        raise SystemExit(1)
    print(f"{PASS} ribbon chrome probe complete")


# The evidence driver executes this with __name__ set to the module stem, so a
# __main__ guard would run nothing and report a pass that proved nothing.
main()
