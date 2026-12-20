# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 R1: the Ribbon tabs page of Edit > Preferences > FoamCAD.

The ribbon is FoamCAD's interface, so this page is where a user chooses what it shows: a preset
(All, Compact, Simple, Custom), one tick per tab with a line on what the tab is for, and a
Groups… button per tab that opens the group customiser (``ribbon_customize``).

It keeps no settings of its own (rule H3). It reads and writes what the More tools menu does:
``Layout/Preset``, ``Layout/PinnedTabs``, ``Layout/ShownTabs`` and ``ShowAdvancedTab``; the rules
are ``layout_context.visible_tab_labels`` and ``layout_context.set_tab_shown``.

Hiding is GUI only (rule H1): a hidden tab's module stays installed and loads on demand, and every
facade operation and MCP tool stays registered. Nothing here touches ``foamcad/``.

Extension tabs (ADR-EXT-001) are read from the live ribbon, so an add-on's tab has a row like a
built-in one. The Material tab (step R4b) needs nothing here but its line in ``TAB_LINES``: a tab
that is not in ``layout_context.DEFAULT_HIDDEN_TABS`` shows by default.

The pure rules are at the top; ``RibbonTabsPage`` is the Qt part.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
try:
    from . import layout_context as lc
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    import layout_context as lc  # type: ignore[no-redef]

ROOT = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
PAGE_NAME = "FoamCADRibbonTabsPage"

#: Preset -> the text of its choice.
PRESET_TEXT = {"all": "All tabs", "compact": "Compact (main tabs, others on demand)",
               "simple": "Simple (5 tabs)", "custom": "Custom"}
PRESET_TIP = ("All shows every tab. Compact shows the main tabs and brings another forward when a tool "
              "needs it. Simple shows Sketch, Design, Display, Assembly and Measure. Custom shows the tabs "
              "ticked below; ticking or unticking a tab switches to Custom.")

#: Tab -> (the one visible line, the hover tip with the rest). D16: one line shows, the rest is on hover.
TAB_LINES = {
    "File": ("Open, save, import and export",
             "Project files, recent files, import and export, revisions, settings and help."),
    "Design": ("Model solids directly",
               "Select, Pull, Move, Fill and Combine, the create tools, fillets, chamfers and features."),
    "Sketch": ("Draw and constrain 2D sketches",
               "New sketches, the draw and modify tools, and constraints."),
    "Surface": ("Curves and surfaces",
                "Curves, surface creation and editing, and surface analysis."),
    "Display": ("Views, styles and the scene",
                "View orientation, display styles, lights and scene, what is shown, and the panels."),
    "Assembly": ("Components and mates",
                 "Components, position, connect (mates, joints), check, present, in-context editing and large "
                 "assemblies."),
    "Measure": ("Measure and check the model",
                "Distances and mass, quality checks and queries. Its Drawing group shows while the Drawing "
                "tab is hidden."),
    "Drawing": ("Drawing sheets and dimensions",
                "Sheets, views, dimensions, annotations, tables and output. Hidden by default: it comes "
                "forward when you use Make Drawing."),
    "Drafting": ("2D drafting",
                 "2D draw, modify and annotate tools, layers and snaps. Uses the Draft module. Hidden by "
                 "default, because the Sketch tab covers most 2D work."),
    "BIM": ("Building elements and IFC",
            "Levels, grids, walls and other building elements, spaces and IFC. Hidden by default."),
    "Repair": ("Find and fix faulty geometry",
               "Geometry checks and the repair tools."),
    "Prepare": ("Prepare geometry for CFD",
                "Flow domains, CFD regions, domain cuts, solver preparation and defeaturing. Its Mesh tools "
                "(such as Mesh to Solid) use the Mesh module."),
    "Regions": ("Name boundaries and zones",
                "Named regions, boundaries and zones, and their checks."),
    "Parameters": ("Driving values and variants",
                   "Parameters and their bindings, variants and studies, configurations and the spreadsheet."),
    "Publish": ("Validate and publish the model",
                "Validation, packaging and publishing for FoamMesh."),
    "Material": ("Materials and fluids",
                 "The material library: assign a material to bodies and choose the domain fluid."),
    "Advanced": ("Developer tools",
                 "Workbench switches, the Python console, macros and the parameter editor. Always shown in "
                 "Advanced and Developer mode."),
}
EXTENSION_LINE = ("Add-on tab", "A tab an installed add-on adds. Hiding it hides the tab only: the add-on stays "
                                "loaded. To switch the add-on off, use Preferences > FoamCAD > Add-ons.")

#: Rule H1, in the plan's words.
OPTIONAL_MODULES_NOTE = ("Optional modules: Drafting uses Draft, Material uses the material library, Mesh tools "
                         "use Mesh; hiding them hides the tools only, modules stay installed and MCP keeps them.")
LOCKED_TIP = "A main tab: always shown."


@dataclass(frozen=True)
class TabChoice:
    """What the page edits: the four settings it shares with the More tools menu."""

    preset: str = lc.DEFAULT_PRESET
    pinned: frozenset = frozenset()
    shown: str = ""
    advanced: bool = False


#: PLAN-034 D1: the choice of a new install, and what Restore defaults gives.
DEFAULT_CHOICE = TabChoice()


@dataclass(frozen=True)
class Row:
    key: str
    text: str
    line: str
    tip: str
    ticked: bool
    locked: bool
    groups: bool  # whether Groups… applies (a built-in tab)


def tab_line(key: str) -> tuple[str, str]:
    """The visible line and the hover tip of a tab; an extension tab gets the add-on wording."""
    return TAB_LINES.get(key, EXTENSION_LINE if key.startswith("ext:") else ("", ""))


def rows(entries, choice: TabChoice, operating_mode: str = "standard") -> tuple[Row, ...]:
    """One row per ribbon tab: *entries* is (key, text) in ribbon order.

    A tick is what the settings show without help from the current tab, so it is the same answer the
    More tools menu gives. Primary tabs are locked on (not in the Simple preset); the Advanced tab is locked on in Advanced and
    Developer mode and is its own setting otherwise.
    """
    keys = [key for key, _text in entries]
    forced = str(operating_mode) in ("advanced", "developer")
    developer = lc.developer_tools_wanted(operating_mode, choice.advanced)
    visible = lc.visible_tab_labels(keys, choice.preset, choice.pinned, None, developer,
                                    *lc.parse_shown(choice.shown))
    result = []
    for key, text in entries:
        line, tip = tab_line(key)
        primary = key in lc.PRIMARY_TABS
        if key == lc.DEVELOPER_TAB:
            ticked, locked = developer, forced
        else:
            # D-B092-2: the Simple preset shows its five tabs only, so no tab is locked on there
            ticked, locked = key in visible, primary and choice.preset != "simple"
        result.append(Row(key, text, line, tip, ticked, locked, not key.startswith("ext:")))
    return tuple(result)


def tick(entries, choice: TabChoice, key: str, ticked: bool, operating_mode: str = "standard") -> TabChoice:
    """*choice* after the user ticks or unticks one tab."""
    if key == lc.DEVELOPER_TAB:
        return replace(choice, advanced=bool(ticked))
    developer = lc.developer_tools_wanted(operating_mode, choice.advanced)
    preset, pinned, shown = lc.set_tab_shown([k for k, _text in entries], key, ticked, choice.preset,
                                             choice.pinned, choice.shown, developer)
    return replace(choice, preset=preset, pinned=frozenset(pinned), shown=shown)


def load_choice(layout, root) -> TabChoice:
    """The stored choice; *layout* and *root* are the ``Layout`` and FoamCAD parameter groups."""
    preset = layout.GetString("Preset", lc.DEFAULT_PRESET)
    return TabChoice(preset if preset in lc.PRESETS else lc.DEFAULT_PRESET,
                     frozenset(filter(None, layout.GetString("PinnedTabs", "").split(","))),
                     layout.GetString("ShownTabs", ""), bool(root.GetBool("ShowAdvancedTab", False)))


def save_choice(layout, root, choice: TabChoice) -> None:
    layout.SetString("Preset", choice.preset)
    layout.SetString("PinnedTabs", ",".join(sorted(choice.pinned)))
    layout.SetString("ShownTabs", choice.shown)
    root.SetBool("ShowAdvancedTab", bool(choice.advanced))


def _ribbon_tabs():  # pragma: no cover - GUI host
    try:
        from . import ribbon

        return getattr(ribbon._SHELL[0], "_foamcad_tabs", None)
    except Exception:  # noqa: BLE001 - no ribbon yet: the page lists the built-in tabs
        return None


def tab_entries(tabs=None) -> list[tuple[str, str]]:
    """(key, text) of every ribbon tab: read live from the ribbon, extension tabs included; without a
    ribbon, the built-in tabs of the specification."""
    if tabs is None:
        from .ribbon_spec import TAB_ORDER

        return [(label, tr(label)) for label in TAB_ORDER]
    return [(lc.tab_key(tabs, index), tabs.tabText(index)) for index in range(tabs.count())]


def _operating_mode() -> str:  # pragma: no cover - GUI host
    import FoamApp

    policy = getattr(FoamApp, "__foamcad_policy__", None)
    return str(getattr(getattr(policy, "mode", None), "value", "standard"))


class RibbonTabsPage:  # pragma: no cover - GUI host
    """The preference page (``FoamGui.addPreferencePage``): ``form``, ``loadSettings``, ``saveSettings``."""

    def __init__(self, parent=None):
        from PySide import QtWidgets

        import FoamGui

        self.form = QtWidgets.QWidget(parent)
        self.form.setObjectName(PAGE_NAME)
        self.form.setWindowTitle(tr("Ribbon tabs"))
        try:
            loader = FoamGui.UiLoader()
        except Exception:  # noqa: BLE001 - fall back to plain Qt widgets
            loader = None

        def stock(name, fallback):
            widget = loader.createWidget(name, self.form) if loader is not None else None
            return widget if widget is not None else fallback(self.form)

        self.tabs = _ribbon_tabs()
        self.entries = tab_entries(self.tabs)
        self.mode = _operating_mode()
        self.choice = self.loaded = DEFAULT_CHOICE
        outer = QtWidgets.QVBoxLayout(self.form)
        top = QtWidgets.QHBoxLayout()
        self.preset = stock("Gui::PrefComboBox", QtWidgets.QComboBox)
        self.preset.setObjectName("FoamCADRibbonTabsPreset")
        for name in lc.PRESETS:
            self.preset.addItem(tr(PRESET_TEXT[name]), name)
        self.preset.setToolTip(tr(PRESET_TIP))
        self.preset.activated.connect(lambda index: self.choose_preset(lc.PRESETS[index]))
        label = QtWidgets.QLabel(tr("Show"), self.form)
        label.setToolTip(tr(PRESET_TIP))
        top.addWidget(label)
        top.addWidget(self.preset, 1)
        outer.addLayout(top)
        grid = QtWidgets.QGridLayout()
        grid.setColumnStretch(1, 1)
        grid.setHorizontalSpacing(16)  # the longest tab name ("Parameters") ran right up to its line
        self.ticks = {}
        for number, row in enumerate(rows(self.entries, self.choice, self.mode)):
            box = stock("Gui::PrefCheckBox", QtWidgets.QCheckBox)
            box.setObjectName("FoamCADRibbonTab_" + row.key)
            box.setText(row.text)
            line = QtWidgets.QLabel(tr(row.line) if row.line else "", self.form)
            line.setObjectName("FoamCADRibbonTabLine_" + row.key)
            tip = tr(row.tip) if row.tip else ""
            if row.key in lc.PRIMARY_TABS:
                tip = (tip + " " + tr(LOCKED_TIP)).strip()
            for widget in (box, line):  # D16: the explanation is on hover, one line shows
                widget.setToolTip(tip)
            box.clicked.connect(lambda checked, key=row.key: self.set_tick(key, checked))
            grid.addWidget(box, number, 0)
            grid.addWidget(line, number, 1)
            if row.groups:
                groups = QtWidgets.QPushButton(tr("Groups…"), self.form)
                groups.setObjectName("FoamCADRibbonTabGroups_" + row.key)
                groups.setToolTip(tr("Choose which groups of this tab show"))
                groups.setEnabled(self.tabs is not None)
                groups.clicked.connect(lambda _checked=False, key=row.key: self.show_groups(key))
                grid.addWidget(groups, number, 2)
            self.ticks[row.key] = box
        outer.addLayout(grid)
        note = QtWidgets.QLabel(tr(OPTIONAL_MODULES_NOTE), self.form)
        note.setObjectName("FoamCADRibbonTabsNote")
        note.setWordWrap(True)
        outer.addWidget(note)
        bottom = QtWidgets.QHBoxLayout()
        restore = QtWidgets.QPushButton(tr("Restore defaults"), self.form)
        restore.setObjectName("FoamCADRibbonTabsRestore")
        restore.setToolTip(tr("The tabs of a new install; OK or Apply keeps them"))
        restore.clicked.connect(self.restore_defaults)
        bottom.addWidget(restore)
        bottom.addStretch(1)
        outer.addLayout(bottom)
        outer.addStretch(1)
        self.refresh()

    # -- the working choice ------------------------------------------------------------

    def refresh(self):
        self.preset.setCurrentIndex(lc.PRESETS.index(self.choice.preset))
        for row in rows(self.entries, self.choice, self.mode):
            box = self.ticks[row.key]
            box.setChecked(row.ticked)
            box.setEnabled(not row.locked)

    def choose_preset(self, preset):
        self.choice = replace(self.choice, preset=preset)
        self.refresh()

    def set_tick(self, key, ticked):
        self.choice = tick(self.entries, self.choice, key, ticked, self.mode)
        self.refresh()

    def restore_defaults(self):
        self.choice = DEFAULT_CHOICE
        self.refresh()

    def show_groups(self, key):
        """Groups…: the group customiser, opened at this tab. It saves on its own OK."""
        from PySide import QtWidgets

        from . import ribbon_customize

        dialog = ribbon_customize.build_dialog(self.tabs, self.form)
        tree = dialog.findChild(QtWidgets.QTreeWidget, "FoamCADCustomizeRibbonTree")
        for index in range(tree.topLevelItemCount() if tree is not None else 0):
            item = tree.topLevelItem(index)
            if item.text(0) == key:
                item.setExpanded(True)
                tree.setCurrentItem(item)
                tree.scrollToItem(item)
        self._groups_dialog = dialog
        (getattr(dialog, "exec", None) or dialog.exec_)()
        self._groups_dialog = None

    # -- FoamCAD's page protocol --------------------------------------------------------

    def loadSettings(self):  # noqa: N802 - FoamCAD API
        import FoamApp

        self.mode = _operating_mode()
        self.choice = self.loaded = load_choice(FoamApp.ParamGet(ROOT + "/Layout"), FoamApp.ParamGet(ROOT))
        self.refresh()

    def saveSettings(self):  # noqa: N802 - FoamCAD API
        import FoamApp

        layout = FoamApp.ParamGet(ROOT + "/Layout")
        if self.choice != self.loaded:
            save_choice(layout, FoamApp.ParamGet(ROOT), self.choice)
        elif self.choice.preset == "custom" and layout.GetString("Preset", "custom") != "custom" \
                and not _foamcad_page_knows_custom():
            # The FoamCAD page saves before this one and its "Ribbon tools" row lists only All, Compact
            # and Simple: it shows a Custom choice as All and would store that on every OK.
            layout.SetString("Preset", "custom")
        self.loaded = self.choice
        tabs = _ribbon_tabs()
        if tabs is not None and hasattr(tabs, "_foamcad_layout_apply"):
            tabs._foamcad_layout_apply()


def _foamcad_page_knows_custom() -> bool:  # pragma: no cover - GUI host
    try:
        from . import preferences_page

        return "custom" in preferences_page.PRESETS
    except Exception:  # noqa: BLE001
        return False


def install():  # pragma: no cover - GUI host
    """Register the page in the FoamCAD group of Preferences (once)."""
    import FoamGui

    if getattr(FoamGui, "_foamcad_ribbon_tabs_page", False):
        return
    FoamGui.addPreferencePage(RibbonTabsPage, "FoamCAD")
    FoamGui._foamcad_ribbon_tabs_page = True
