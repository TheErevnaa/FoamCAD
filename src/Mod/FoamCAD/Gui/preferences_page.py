# SPDX-License-Identifier: LGPL-2.1-or-later
"""D-13: FoamCAD's page in Edit > Preferences.

The settings FoamCAD already reads, in one place, on FoamCAD's own preference
dialog (``FoamGui.addPreferencePage``) and built from its stock ``Gui::Pref*``
widgets. As with the Assembly page, a Python page loads and saves by hand.
"""

from __future__ import annotations

import os

import FoamApp
import FoamGui

from . import i18n
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
    from .number_box import number_spin_box
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]
    from number_box import number_spin_box  # type: ignore[no-redef]

HOSTED = bool(os.environ.get("EREVNAA_HOSTED", "").strip())  # Erevnaa.AI started this FoamCAD
ROOT = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
MODES = ("standard", "advanced", "developer")
PRESETS = ("all", "compact", "simple", "custom")

# (group, key, label, kind, default, tooltip); kind is bool, int or a choice tuple
SETTINGS = (
    ("", "OperatingMode", "Interface mode", MODES, "standard",
     "Standard shows the ribbon only; Advanced and Developer add FoamCAD's native tools"),
    ("", "ShowAdvancedTab", "Show the Advanced tab (developer tools)", bool, False,
     "FoamCAD's workbench switches, Python console, macros and parameter editor. Always shown in "
     "Advanced and Developer mode; their commands stay reachable through Find Command"),
    ("/Layout", "Preset", "Ribbon tools", PRESETS, "custom",
     "All tools; a compact Design tab with the rest listed by name; Simple, five tabs "
     "(Sketch, Design, Display, Assembly, Measure); or Custom, the tabs ticked on the Ribbon tabs page"),
    ("/Layout", "RibbonMinimized", "Start with the ribbon minimised", bool, False,
     "Show only the tab row; double-click a tab to toggle"),
    ("/Layout", "TasksPinned", "Keep the Tasks panel open after editing", bool, False,
     "Otherwise it hides itself when a tool finishes"),
    ("/Layout", "IdleSuggestions", "Show idle modelling suggestions", bool, False,
     "FoamCAD's task-panel suggestions while no tool is running"),
    ("", "AccessibilityMode", "Accessibility", ("default", "high-contrast", "colour-blind"), "default",
     "High contrast: black, white and yellow with a thick focus ring. Colour-blind: selection and "
     "highlight in colours that stay apart under red-green and blue-yellow deficiency"),
    ("", "UpdateCheckEnabled", "Check for updates (off by default)", bool, False,
     "Lets Help > Check for Updates contact the feed address below; FoamCAD never checks by itself"),
    ("", "UpdateFeedUrl", "Update feed address", str, "",
     "A JSON file {\"version\": \"x.y.z\", \"url\": \"...\"} on a server you trust"),
    ("", "ViewportKeys", "Single-key tool shortcuts in the 3D view", bool, True,
     "P for Pull, M for Move and so on, while the 3D view has focus"),
    ("", "ViewportContextActions", "FoamCAD right-click menu in the 3D view", bool, True,
     "Off: right-click shows FoamCAD's native menu"),
    ("", "ShowToolGuides", "Show tool guides", bool, False,
     "A tool's sub-modes and how-to beside its options"),
    ("", "ShowToolGuidance", "Show tool guidance in panels", bool, False,
     "Off: a tool's panel shows one prompt line and the full explanation is the hover tip of the tool's name"),
    ("", "ShowRuler", "Show the distance ruler", bool, False,
     "Exact-entry ruler for Direct Edit distances, bottom right"),
    ("", "AutosaveEnabled", "Save recovery copies", bool, True,
     "Periodic recovery copies of modified documents"),
    ("", "AutosaveMinutes", "Recovery interval (minutes)", int, 4, ""),
    ("", "AutosaveKeep", "Recovery copies kept per document", int, 10, ""),
    ("/Performance", "BackgroundPreview", "Compute large previews in the background", bool, True,
     "Keeps the window responsive while a preview of a large model is built"),
    ("/Performance", "BackgroundFaceThreshold", "Background preview from (faces)", int, 120,
     "Models with at least this many faces preview in the background"),
    ("/Performance", "FastOrbit", "Show bounding boxes while orbiting very large models", bool, False,
     "Off by default. While the camera moves, a model with many bodies is drawn as shaded bounding "
     "boxes (sketches and datums are hidden meanwhile); never during sketch edit, tools or dialogs. "
     "The full model returns a quarter of a second after the view stops"),
    ("/Performance", "FastOrbitMinObjects", "Bounding boxes while orbiting from (bodies)", int, 1000,
     "Models with at least this many visible bodies use the bounding-box preview while the camera moves"),
    ("/Performance", "CoreBudget", "Cores used for computing (0 = automatic)", int, 0,
     "How many cores a heavy operation may use. 0 picks the number of logical cores minus 2, between 4 and 8. "
     "A value is kept between 4 and the machine's core count (at least 8). Takes effect after a restart"),
    ("", "AgentSessionsAutomatic", "Allow agent sessions automatically", bool, True,
     "Every open document is reachable by local agents (MCP) without Start Agent Session"),
    ("", "ShowAgentStepsSeconds", "Show steps made by a connected program (seconds, 0 = off)", float, 1.0,
     "Each operation is shown with its values, then what it made stays marked this long. The window stays free"),
    ("", "FollowAgent", "Follow the agent", bool, HOSTED,
     "The view brings in what a connected program makes, unless you have just moved the camera"),
    ("", "CheckpointPruneAppData", "Remove app-data checkpoints after the first save", bool, True,
     "Once a new document is saved, its checkpoints live beside the file; the verified app-data copies are deleted"),
    ("", "CrashDumpsKept", "Crash dumps kept", int, 5,
     "A native crash writes a minidump (crash-<pid>-<time>.dmp) to the folder below; "
     "older ones are deleted at startup"),
    # PLAN-028 SR-1: Display > Scene
    ("/Scene", "FloatingLightCard", "Floating light card", bool, True,
     "Show the everyday options of the selected scene light in the corner of the 3D view"),
    ("/Scene", "ShowGizmos", "Show the handles of new lights", bool, True,
     "A new scene light shows its gizmo (drag it to move or aim the light)"),
    ("/Scene", "GizmoSize", "Light handle size", ("S", "M", "L"), "M",
     "Size of the light gizmos on screen; they keep that size at any zoom"),
    ("/Scene", "SnapTarget", "Snap a spot's target to the model", bool, True,
     "A spot light's target lands on the surface under the cursor when its handle is let go"),
    # PLAN-028 SR-3: texture tile size (CAD.APPEARANCE.SET uses it when no tile size is given)
    ("/Scene", "TextureTileSize", "Texture tile size (mm)", float, 0.0,
     "Size of one repeat of a texture on the model; 0 takes it from the object's size"),
    # PLAN-028 PC (SM04, SM05): the SpaceMouse options (Gui/spacemouse_services.py; upstream wording)
    ("/SpaceMouse", "SpaceMouseOrbitSelection", "Rotate around the selection", bool, False,
     'Same as the Rotate Around Selection button. Sets the navigation rotation mode to "Window center" while on'),
    ("/SpaceMouse", "SpaceMouseCenterSelection", "Bring the selection to the middle of the view", bool, True,
     "When something is selected, with rotate around the selection on"),
    ("/SpaceMouse", "SpaceMouseLockPan", "Keep it in the middle: rotate and zoom only", bool, True,
     "With rotate around the selection on, the sideways and up/down axes are switched off while something is "
     "selected"),
    ("/SpaceMouse", "SpaceMouseSketchNoRotation", "No rotation while editing a sketch", bool, False,
     "Panning and zooming keep working; the rotation lock comes back as it was when the sketch is closed"),
)

# PLAN-028 PB (PF01-PF08, PF24, PF34): the new-document scene, the scene panels and the floating property view
def _pb_settings():
    from foamcad.scene import model as m

    return (
        ("/Scene", "AutoScene", "New documents get a scene, lights and a grid", bool, True,
         "A new empty document starts with the scene effects, the lights below and the dynamic grid"),
        ("/Scene", "StartRig", "Lights of a new document", m.START_RIGS, "Three-point",
         "The light rig the new-document scene starts with"),
        ("/Scene", "AutoGrid", "New documents get the dynamic grid", bool, True, ""),
        ("/Scene", "AutoGroundPlane", "... with a ground plane", bool, False,
         "The new grid has its solid ground, which receives shadows"),
        ("/Scene", "AutoSceneOnOpen", "Add the scene to opened documents without one", bool, False, ""),
        ("/Scene", "DefGridStyle", "Style of a new grid", m.GRID_STYLES, "Grid",
         "Square grid, or a compass rose (north = +Y)"),
        ("/Scene", "UserTextureDir", "Your texture folder", str, "",
         "Pictures in this folder join the texture gallery of Appearance"),
        ("/Scene", "FontScale", "Text size of the scene panels", float, 1.0,
         "The light card and the scene panels opened next, times the application font"),
        ("/Scene", "FloatingPanel", "Floating property view over the 3D view", bool, False,
         "The property view and the task view move into a panel over the 3D view, with Properties and Task tabs"),
        ("/Scene", "PanelVisibility", "Floating panel visibility", m.PANEL_VISIBILITIES, "Fixed",
         "Rolled up: only its tabs until the mouse is over it. Autohide: slides away, comes back when the mouse "
         "touches the screen edge on its side"),
        ("/Scene", "KeepOpenOnTask", "Keep it open while a task is open", bool, True, ""),
        ("/Scene", "ShowOnSelection", "Open it when something is selected", bool, True, "Rolled up and Autohide"),
        ("/Scene", "AutoTask", "Show the Task tab when a task opens", bool, True, ""),
        ("/Scene", "PanelEasing", "Floating panel animation", m.PANEL_EASINGS, "OutQuart",
         "Out curves start fast and slow down at the end"),
        ("/Scene", "PanelAnimMs", "Floating panel animation time (ms)", int, 200, ""),
        ("/Scene", m.WARN_ADDON_KEY, "Warn when the older Display Tools add-on is installed", bool, True, ""),
    )


#: D-B092-4: the page's headings, each above the row it names (one long page had one heading)
_HEADINGS = {"OperatingMode": "Interface", "Preset": "Ribbon and panels", "AccessibilityMode": "General",
             "AutosaveEnabled": "Recovery copies", "BackgroundPreview": "Performance",
             "AgentSessionsAutomatic": "Agents and crash dumps", "FloatingLightCard": "Scene lights",
             "SpaceMouseOrbitSelection": "SpaceMouse", "AutoScene": "New documents and scene panels"}

#: FontScale and PanelAnimMs ranges: (minimum, maximum, decimals, step)
_PB_RANGES = {"ShowAgentStepsSeconds": (0.0, 30.0, 1, 0.5), "FontScale": (0.8, 1.4, 2, 0.05), "PanelAnimMs": (0, 2000, 0, 50)}


#: BUG-2459: a choice setting's values in words; the stored value is taken by index, never by text.
_CHOICE_TEXT = {"standard": "Standard", "advanced": "Advanced", "developer": "Developer", "all": "All",
                "compact": "Compact", "simple": "Simple", "custom": "Custom", "default": "Default",
                "high-contrast": "High contrast", "colour-blind": "Colour-blind",
                "S": "Small", "M": "Medium", "L": "Large"}
_CHOICE_TEXT.update({name: name for name in ("OutQuart", "OutCubic", "OutQuint", "OutExpo", "OutBack", "InOutExpo",
                                             "InOutCubic", "Linear")})  # PLAN-028 PB: stock easing names

_STOCK = {bool: "Gui::PrefCheckBox", int: "Gui::PrefSpinBox", float: "Gui::PrefDoubleSpinBox",
          str: "Gui::PrefLineEdit"}


def _widget(loader, kind, label, parent):
    from PySide import QtWidgets

    stock = _STOCK.get(kind, "Gui::PrefComboBox")
    widget = loader.createWidget(stock, parent) if loader is not None else None
    if widget is None:  # stock widget unavailable: the Qt class it derives from
        widget = {bool: QtWidgets.QCheckBox, int: QtWidgets.QSpinBox, float: QtWidgets.QDoubleSpinBox,
                  str: QtWidgets.QLineEdit}.get(kind, QtWidgets.QComboBox)(parent)
    if kind is bool:
        widget.setText(tr(label))
    elif kind is int:
        widget.setRange(0, 100000)
    elif kind is float:
        widget.setRange(0.0, 100000.0)
        widget.setDecimals(1)
    elif kind is str:
        widget.setPlaceholderText(tr("none"))
    else:
        widget.addItems([tr(_CHOICE_TEXT.get(value, value.capitalize())) for value in kind])
    return widget


def _choose_folder(parent, edit):  # pragma: no cover - GUI
    """PLAN-028 PC (TX19): a folder dialog that fills `edit` (kept as it was on Cancel)."""
    from PySide import QtWidgets

    folder = QtWidgets.QFileDialog.getExistingDirectory(parent, tr("Your texture folder"), edit.text())
    if folder:
        edit.setText(folder)


def _heading(layout, parent, text):  # pragma: no cover - GUI
    """A bold heading row, as "Default scene of new documents" is drawn."""
    from PySide import QtWidgets

    layout.addRow(QtWidgets.QLabel("<b>%s</b>" % i18n.tr(text), parent))


def _wheel_scrolls_page(form):  # pragma: no cover - GUI
    """D-B092-4: a wheel turn over a list or number box the user has not clicked scrolls the page and leaves the
    value alone (one Transparency value was changed in passing), as the Options panel does (BUG-2997)."""
    from PySide import QtCore, QtWidgets

    from .options_host import _event_filter

    def wheel(watched, event):
        if event.type() != QtCore.QEvent.Wheel or watched.hasFocus():
            return False
        parent = watched.parentWidget()
        while parent is not None and not isinstance(parent, QtWidgets.QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            QtWidgets.QApplication.sendEvent(parent.verticalScrollBar(), event)
        return True

    form._foamcad_wheel_guard = _event_filter(wheel, form)
    for widget in form.findChildren(QtWidgets.QAbstractSpinBox) + form.findChildren(QtWidgets.QComboBox):
        widget.setFocusPolicy(QtCore.Qt.StrongFocus)
        widget.installEventFilter(form._foamcad_wheel_guard)


def diagnostics_dir():
    """The folder Init.py and FoamCAD.exe write fault.log and crash dumps to."""
    import os

    return os.path.join(FoamApp.getUserAppDataDir(), "Diagnostics")  # i18n-ok: folder name


def shown_choices(key, choices):
    """The choices the page offers: of the interface modes the ones this build's profile can run (F-19-8), as the
    UI Mode command does (``ribbon._choose_mode``); a stored other mode reads as the default."""
    if key != "OperatingMode":
        return choices
    from foamcad.capability.modes import BuildProfile, offered_modes  # noqa: PLC0415

    profile = getattr(getattr(FoamApp, "__foamcad_policy__", None), "profile", BuildProfile.STANDARD)
    return tuple(mode.value for mode in offered_modes(profile))


class PreferencesPage:
    def __init__(self, parent=None):
        from PySide import QtCore, QtWidgets

        self.form = QtWidgets.QWidget(parent)
        self.form.setWindowTitle(tr("FoamCAD"))
        layout = QtWidgets.QFormLayout(self.form)
        try:
            loader = FoamGui.UiLoader()
        except Exception:  # noqa: BLE001 - fall back to plain Qt widgets
            loader = None
        self.widgets = {}
        for group, key, label, kind, default, tip in SETTINGS + _pb_settings():  # PLAN-028 PB rows at the end
            kind = shown_choices(key, kind)
            widget = _widget(loader, kind, label, self.form)
            widget.setObjectName("FoamCADPref_" + key)
            widget.setToolTip(i18n.tr(tip))
            if key in _HEADINGS:
                _heading(layout, self.form, _HEADINGS[key])
            if kind is bool:
                widget.setText(i18n.tr(label))
                layout.addRow(widget)
            elif key == "UserTextureDir":
                # PLAN-028 PC (TX19): Choose… beside Your texture folder (upstream browse:UserTextureDir);
                # D-B092-4: on the field's own line, not on a line of its own further down
                choose = QtWidgets.QPushButton(i18n.tr("Choose…"), self.form)
                choose.setObjectName("FoamCADPref_UserTextureDirChoose")
                choose.setToolTip(i18n.tr("Pick the folder of your texture pictures"))
                choose.clicked.connect(lambda _=False, edit=widget: _choose_folder(self.form, edit))
                row = QtWidgets.QHBoxLayout()
                row.addWidget(widget, 1)
                row.addWidget(choose)
                layout.addRow(i18n.tr(label), row)
            else:
                layout.addRow(i18n.tr(label), widget)
            self.widgets[key] = (group, kind, default, widget)
        _heading(layout, self.form, "Viewport quality")
        # D8 (R5-m67): viewport quality, FoamCAD's own View parameters.
        from . import viewport_quality as quality

        self.viewport = {}
        for knob in quality.KNOBS:
            combo = QtWidgets.QComboBox(self.form)
            combo.setObjectName("FoamCADPref_Viewport_" + knob.stock_key)
            combo.addItems([i18n.tr(choice) for choice in knob.choices])
            combo.setToolTip(knob.tip)
            layout.addRow(i18n.tr(knob.label), combo)
            self.viewport[knob.stock_key] = combo
        # UX-6: the interface language. Follow FoamCAD's, English, or a shipped catalogue.
        _heading(layout, self.form, "Language and diagnostics")
        self.language = QtWidgets.QComboBox(self.form)
        self.language.setObjectName("FoamCADPref_Language")
        self.language.addItem(i18n.tr("Follow FoamCAD"), "auto")
        for code, name in i18n.available_languages():
            self.language.addItem(name, code)
        self.language.setToolTip(i18n.tr("Language of FoamCAD's ribbon, panels and this page; applied at once"))
        layout.addRow(i18n.tr("Language"), self.language)
        # Where native crash dumps and fault.log go (BUG-100); read-only.
        folder = QtWidgets.QLabel(diagnostics_dir(), self.form)
        folder.setObjectName("FoamCADPref_DiagnosticsFolder")
        folder.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        folder.setToolTip(tr("Crash dumps (crash-*.dmp), fault.log and crash reports"))
        layout.addRow(i18n.tr("Crash dumps folder"), folder)
        self._scene_defaults(layout)
        self._pb_rows(layout)
        _wheel_scrolls_page(self.form)

    def _pb_rows(self, layout):
        """PLAN-028 PB (PF08, PF34, PF41): the ranges of the PB rows, Export settings... and Reset all."""
        from PySide import QtWidgets

        for key, (low, high, decimals, step) in _PB_RANGES.items():
            widget = self.widgets[key][3]
            widget.setRange(low, high)
            widget.setSingleStep(step)
            if hasattr(widget, "setDecimals"):
                widget.setDecimals(decimals)
        row = QtWidgets.QHBoxLayout()
        export = QtWidgets.QPushButton(i18n.tr("Export settings…"), self.form)
        export.setObjectName("FoamCADPref_SceneExport")
        export.setToolTip(i18n.tr("Save the Scene preferences to a parameter file"))
        export.clicked.connect(self._export_scene)
        reset = QtWidgets.QPushButton(i18n.tr("Reset all"), self.form)
        reset.setObjectName("FoamCADPref_SceneResetAll")
        reset.setToolTip(i18n.tr("Fill every Scene setting with FoamCAD's own; OK or Apply keeps them"))
        reset.clicked.connect(self._reset_scene)
        row.addWidget(export)
        row.addWidget(reset)
        layout.addRow(row)

    def _reset_scene(self):
        from foamcad.scene import model as m

        self._show_scene(m.defaults(m.SCENE_FIELDS))
        for _group, key, _label, kind, default, _tip in _pb_settings() + tuple(
                row for row in SETTINGS if row[0] == "/Scene"):
            set_setting(self.widgets[key][3], kind, default)

    def _export_scene(self):  # pragma: no cover - GUI
        from PySide import QtWidgets

        path, _ = QtWidgets.QFileDialog.getSaveFileName(self.form, i18n.tr("Export settings"), "Scene.FCParam",
                                                        i18n.tr("Parameter files (*.FCParam)"))
        if path:
            FoamApp.ParamGet(ROOT + "/Scene").Export(path)

    def _scene_defaults(self, layout):
        """PLAN-028 SR-1: the scene a new document starts with (CAD.SCENE.ENSURE / RESET read it)."""
        from PySide import QtWidgets

        from foamcad.scene import model as m

        title = QtWidgets.QLabel("<b>%s</b>" % i18n.tr("Default scene of new documents"), self.form)
        layout.addRow(title)
        self.scene = {}
        for field in m.SCENE_FIELDS:
            widget = scene_widget(field, self.form)
            widget.setObjectName("FoamCADPref_Scene_" + field.name)
            widget.setToolTip(i18n.tr(field.doc))
            if field.kind == "bool":
                widget.setText(i18n.tr(scene_label(field)))
                layout.addRow(widget)
            else:
                layout.addRow(i18n.tr(scene_label(field)), widget)
            self.scene[field.name] = (field, widget)
        row = QtWidgets.QHBoxLayout()
        current = QtWidgets.QPushButton(i18n.tr("Use the current scene"), self.form)
        current.setObjectName("FoamCADPref_SceneUseCurrent")
        current.setToolTip(i18n.tr("Fill these defaults from the scene settings of the active document"))
        current.clicked.connect(self._use_current_scene)
        factory = QtWidgets.QPushButton(i18n.tr("Factory defaults"), self.form)
        factory.setObjectName("FoamCADPref_SceneFactory")
        factory.setToolTip(i18n.tr("Fill these defaults with FoamCAD's own"))
        factory.clicked.connect(lambda: self._show_scene(m.defaults(m.SCENE_FIELDS)))
        row.addWidget(current)
        row.addWidget(factory)
        layout.addRow(row)

    def _show_scene(self, values):
        for name, (field, widget) in self.scene.items():
            if name in values:
                set_scene_value(field, widget, values[name])

    def _use_current_scene(self):  # pragma: no cover - GUI
        from foamcad.scene import model as m
        from foamcad.scene import objects as so

        doc = FoamApp.ActiveDocument
        scene = so.scene_of(doc) if doc is not None else None
        if scene is not None:
            self._show_scene(so.read_properties(scene, m.SCENE_FIELDS))

    def loadSettings(self):  # noqa: N802 - FoamCAD API
        from . import viewport_quality as quality

        for key, choice in quality.load(quality.group()).items():
            self.viewport[key].setCurrentIndex(quality.knob(key).choices.index(choice))
        index = self.language.findData(i18n.preference_value())
        self.language.setCurrentIndex(index if index >= 0 else 0)
        for key, (group, kind, default, widget) in self.widgets.items():
            params = FoamApp.ParamGet(ROOT + group)
            if kind is bool:
                widget.setChecked(params.GetBool(key, default))
            elif kind is int:
                widget.setValue(params.GetInt(key, default))
            elif kind is float:
                widget.setValue(params.GetFloat(key, default))
            elif kind is str:
                widget.setText(params.GetString(key, default))
            else:
                value = params.GetString(key, default)
                widget.setCurrentIndex(kind.index(value) if value in kind else kind.index(default))
        from foamcad.scene import handlers as scene_handlers

        self._show_scene(scene_handlers.preference_defaults())

    def saveSettings(self):  # noqa: N802 - FoamCAD API
        from . import viewport_quality as quality

        quality.save(quality.group(), {key: quality.knob(key).choices[combo.currentIndex()]
                                       for key, combo in self.viewport.items()})
        before = FoamApp.ParamGet(ROOT).GetString("OperatingMode", "standard")
        FoamApp.ParamGet(ROOT).SetString(i18n.PREF_KEY, self.language.currentData() or "")
        for key, (group, kind, _default, widget) in self.widgets.items():
            params = FoamApp.ParamGet(ROOT + group)
            if kind is bool:
                params.SetBool(key, widget.isChecked())
            elif kind is int:
                params.SetInt(key, widget.value())
            elif kind is float:
                params.SetFloat(key, float(widget.value()))
            elif kind is str:
                params.SetString(key, widget.text().strip())
            else:
                params.SetString(key, kind[widget.currentIndex()])
        scene = FoamApp.ParamGet(ROOT + "/Scene")
        for name, (field, widget) in self.scene.items():
            store_scene_value(scene, field, scene_value(field, widget))
        _apply(before)
        try:  # PLAN-028 PC (SM04, SM05): the SpaceMouse options take effect at once
            from .spacemouse_services import apply_all

            apply_all()
        except Exception as exc:  # noqa: BLE001 - a page save must not fail on it
            FoamApp.Console.PrintWarning(f"[FoamCAD] SpaceMouse options: {exc}\n")
        try:  # PLAN-028 PB (PF34): the floating property view follows its preference at once
            from .scene_fx import pb_floating

            pb_floating.apply_prefs()
        except Exception as exc:  # noqa: BLE001 - the page is saved; the panel waits for a restart
            FoamApp.Console.PrintWarning(f"[FoamCAD] floating panel: {exc}\n")


def set_setting(widget, kind, value):
    """Show `value` of a SETTINGS row of `kind` on its widget (the Reset all button, PLAN-028 PB)."""
    if kind is bool:
        widget.setChecked(bool(value))
    elif kind in (int, float):
        widget.setValue(value)
    elif kind is str:
        widget.setText(str(value))
    else:
        widget.setCurrentIndex(kind.index(value) if value in kind else 0)


def scene_label(field) -> str:
    """'ShadowDarkness' -> 'Shadow darkness' (the panel's wording)."""
    from .scene_fx.panels import label_of

    return label_of(field)


def scene_widget(field, parent):
    """A plain Qt editor for one scene default (the stock Pref* widgets bind one key each; these are saved
    by hand like the rest of the page)."""
    from PySide import QtWidgets

    if field.kind == "bool":
        return QtWidgets.QCheckBox(parent)
    if field.kind == "enum":
        combo = QtWidgets.QComboBox(parent)
        combo.addItems([i18n.tr(choice) for choice in field.choices])
        return combo
    if field.kind == "int":
        widget = QtWidgets.QSpinBox(parent)
        widget.setRange(int(field.minimum or 0), int(field.maximum or 100000))
        return widget
    widget = number_spin_box(parent)
    widget.setDecimals(2)
    widget.setRange(field.minimum if field.minimum is not None else -1.0e6,
                    field.maximum if field.maximum is not None else 1.0e6)
    widget.setSingleStep(0.05 if (field.maximum or 10) <= 4 else 1.0)
    if field.kind == "length":
        widget.setSuffix(" mm")
    return widget


def set_scene_value(field, widget, value):
    if field.kind == "bool":
        widget.setChecked(bool(value))
    elif field.kind == "enum":
        widget.setCurrentIndex(field.choices.index(value) if value in field.choices else
                               field.choices.index(field.default))
    else:
        widget.setValue(value)


def scene_value(field, widget):
    if field.kind == "bool":
        return widget.isChecked()
    if field.kind == "enum":
        return field.choices[widget.currentIndex()]
    return widget.value()


def store_scene_value(params, field, value):
    """Write one scene default the way ``foamcad.scene.handlers.preference_defaults`` reads it back."""
    if field.kind == "bool":
        params.SetBool(field.name, bool(value))
    elif field.kind == "int":
        params.SetInt(field.name, int(value))
    elif field.kind == "enum":
        params.SetString(field.name, str(value))
    else:
        params.SetFloat(field.name, float(value))


def _apply(mode_before):  # pragma: no cover - GUI
    """Apply what can change without a restart."""
    from . import ribbon
    from .layout_context import apply_idle_suggestions

    language = i18n.current_language()
    if i18n.apply_preference() != language:  # UX-6: re-label what is already on screen
        ribbon.retranslate()
        from .panel_publish import retranslate

        retranslate()
    mode = FoamApp.ParamGet(ROOT).GetString("OperatingMode", "standard")
    if mode != mode_before:
        ribbon.set_ui_mode(mode)
    apply_idle_suggestions(FoamApp)
    from PySide import QtWidgets

    tasks = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "Tasks")
    pin = getattr(tasks, "_foamcad_pin", None)
    if pin is not None:  # BUG-4771: the dock keeps its own copy of the setting; its tick sets both
        pin.setChecked(FoamApp.ParamGet(ROOT + "/Layout").GetBool("TasksPinned", False))
    from . import accessibility

    accessibility.apply()
    from .agent_session import apply_agent_access

    apply_agent_access()
    dock = ribbon._SHELL[0]
    tabs = getattr(dock, "_foamcad_tabs", None)
    if tabs is not None:
        if hasattr(tabs, "_foamcad_layout_apply"):
            tabs._foamcad_layout_apply()
        ribbon.set_ribbon_minimized(
            dock, tabs, FoamApp.ParamGet(ROOT + "/Layout").GetBool("RibbonMinimized", False),
            persist=False)
    from . import autosave

    if autosave._TIMER[0] is not None:
        minutes = max(1, FoamApp.ParamGet(ROOT).GetInt("AutosaveMinutes", 4))
        autosave._TIMER[0].setInterval(minutes * 60 * 1000)
    if autosave._STORE[0] is not None:  # BUG-4806
        autosave._STORE[0].keep = max(1, FoamApp.ParamGet(ROOT).GetInt("AutosaveKeep", 10))


def _register_group_icon():
    """BUG-358: the dialog asks for the icon named ``preferences-foamcad`` and
    FoamCAD has none, so it printed "Cannot find icon" on every open. Register
    that name from a stock FoamCAD SVG (the Workbenches preferences glyph the
    ``options`` button already uses); no new artwork is added."""
    from pathlib import Path

    from .icon_map import icon_path

    name = "preferences-foamcad"
    if FoamGui.isIconCached(name):
        return
    path = icon_path("options")
    try:
        FoamGui.addIcon(name, Path(path).read_bytes(), "SVG")
    except OSError:  # a qrc path in a portable layout: addIcon loads it by name
        FoamGui.addIcon(name, path, "SVG")


def install():  # pragma: no cover - GUI
    FoamGui.addPreferencePage(PreferencesPage, "FoamCAD")
    try:  # PLAN-034 R3b: the Add-on Manager, next to this page (it replaces the Disabled extensions field)
        from .addons_page import install as install_addons

        install_addons()
    except Exception as exc:  # noqa: BLE001 - this page must still be there
        FoamApp.Console.PrintWarning(f"[FoamCAD] add-ons page: {exc}\n")
    try:
        _register_group_icon()
    except Exception as exc:  # noqa: BLE001 - a missing glyph must not lose the page
        FoamApp.Console.PrintWarning(f"[FoamCAD] preferences icon: {exc}\n")
