# SPDX-License-Identifier: LGPL-2.1-or-later
"""Seeded defaults: the settings FoamCAD chooses on a first run (R5 P13, P14).

Two R5 items turn out to be the same job. P14 wants the mouse a SpaceClaim user
already has; P13 wants a sketch that opens square-on with a grid under it. Both
are satisfied by parameters FoamCAD already reads -- nothing here implements a
navigation style or draws a grid -- and both have to be applied without ever
overwriting a choice the user made. That shared discipline is why they share a
module rather than each growing their own copy of it.

**Everything below is a stock FoamCAD parameter.** Each `Setting` names the
plan item it serves and why it is set, and `Test/test_defaults.py` reads the
FoamCAD sources in this tree back to confirm the parameter is one FoamCAD
actually consults.

*The navigation profile (P14).* FoamCAD's shipped default,
`Gui::CADNavigationStyle`, gives the middle mouse button to panning and puts
spin on Shift with the right button, so a modeller's habits fight the viewport
from the first drag. `Gui::BlenderNavigationStyle` is the one shipped style
that binds it the way SpaceClaim does -- read out of
`src/Gui/Navigation/BlenderNavigationStyle.cpp`, whose combo switch maps
`BUTTON3DOWN` to `DRAGGING`, `SHIFTDOWN | BUTTON3DOWN` to `PANNING` and
`CTRLDOWN | BUTTON3DOWN` to `ZOOMING`, with `Quarter/Mouse.cpp:196` mapping
`Qt::MiddleButton` to `BUTTON3`. SolidWorks' style spins on the middle button
too but pans on Ctrl; CAD, Revit, Inventor, OpenCascade and TinkerCAD all pan
on it instead.

`RotationMode` is set for a reason worth stating, because the plan did not name
it: mode 0, the shipped default, spins about the centre of the window, while
mode 1 spins about the point under the cursor. Seeding middle-button spin
without it would leave the wheel zooming toward the cursor while the drag
orbits somewhere else -- neither FoamCAD's behaviour nor SpaceClaim's, but a
third thing worse than either.

*The sketch environment (P13).* `ShowGrid` and `SnapToGrid` both ship off in
the stock Sketcher, so FoamCAD seeds both on (BUG-2935). Their scope differs and the difference is worth knowing: `SnapToGrid` is
subscribed -- `SnapManager::ParameterObserver` attaches to the group -- so it
takes effect immediately, everywhere. `ShowGrid` is not. It is read once when a
`ViewProviderSketch` is constructed, and *after* a saved sketch has restored
its own stored value. So the seed reaches sketches created from here on and
documents opened after startup, and deliberately does not reach a sketch that
already has an answer of its own. A user who turned the grid off on a sketch
and saved it keeps it off. That is a limitation, and it is the right one.

**Seeded once, then never again.** `Init.py` runs at every launch, so defaults
applied unconditionally would silently undo the user's own choices on every
restart -- a preferences page whose settings do not survive a restart is worse
than no page. Two guards prevent that: a marker in FoamCAD's own parameter
group records that seeding has happened, and even on that first run a key
already present in the target group is left alone, so a user arriving from an
existing FoamCAD profile keeps what they had.

Pure, like the rest of `support`: nothing here imports FoamCAD. `apply_defaults`
takes the parameter-group factory as an argument, the same way
`install_excepthook` takes the App-side values it needs, which is what makes
both testable on a bare interpreter.
"""

from __future__ import annotations

from dataclasses import dataclass


#: FoamCAD's own group, which is where the seeded marker lives. It does not
#: live beside the settings themselves: a marker in FoamCAD's namespace would
#: be a FoamCAD key that follows the user into a plain FoamCAD install.
MARKER_GROUP = "User parameter:BaseApp/Preferences/Mod/FoamCAD"

#: The marker key. Its value is the revision, not a bare flag, so a later
#: revision can tell "never seeded" from "seeded under R5".
SEED_MARKER = "SeededDefaults"

#: Every profile revision, oldest first. A setting added later names the
#: revision that introduced it (`Setting.since`), and a profile stamped with an
#: older revision is offered exactly those settings (BUG-012).
REVISIONS = ("r5", "r6", "r7", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15", "r16", "r17", "r18",
             "r19", "r20")

#: The revision this module writes.
PROFILE_REVISION = REVISIONS[-1]

#: Where FoamCAD keeps the view settings the navigation styles read.
VIEW_GROUP = "User parameter:BaseApp/Preferences/View"

#: Where `ViewProviderSketch` reads the grid settings.
SKETCH_GROUP = "User parameter:BaseApp/Preferences/Mod/Sketcher/General"

#: Where `ViewProviderSketch` and `TaskDlgEditSketch` read the Esc behaviour.
SKETCHER_GROUP = "User parameter:BaseApp/Preferences/Mod/Sketcher"

#: Where `SnapManager` reads the snap settings.
SNAP_GROUP = "User parameter:BaseApp/Preferences/Mod/Sketcher/Snap"

#: Where Draft's snapper reads its grid settings (`draftutils.params`).
DRAFT_GROUP = "User parameter:BaseApp/Preferences/Mod/Draft"

#: Where `ViewProviderPartExt::loadParameter` reads the tessellation settings.
PART_GROUP = "User parameter:BaseApp/Preferences/Mod/Part"

#: Where `StartupPostProcess::activateWorkbench` and the Workbenches page read the default workbench.
GENERAL_GROUP = "User parameter:BaseApp/Preferences/General"

#: Where `Gui::Document` and `foamcad.cad.undo_depth` read the undo depth.
DOCUMENT_GROUP = "User parameter:BaseApp/Preferences/Document"

#: FoamCAD's default undo depth (BUG-242); FoamCAD ships 20.
DEFAULT_UNDO_DEPTH = 100


@dataclass(frozen=True)
class Setting:
    """One parameter to seed.

    `kind` is spelled the way `ParameterGrp.GetContents()` reports it --
    "String", "Boolean", "Integer" -- so a plan can be compared against what a
    group already holds without a second vocabulary in between. `item` names
    the R5 plan item the setting serves, so nothing sits in this table without
    a reason someone can look up. `since` is the profile revision that added
    it.

    `replaces` is the value an earlier revision seeded for the same key, or a
    tuple of them when it changed more than once. A profile still holding
    exactly one of those values never chose it -- FoamCAD did -- so the key is
    rewritten; any other value is the user's and is kept (BUG-2268, BUG-2276:
    the display caps seeded by r10 and r11).
    """

    group: str
    kind: str
    name: str
    value: object
    item: str
    why: str
    since: str = REVISIONS[0]
    replaces: object = None


#: The defaults. Every entry is a stock FoamCAD parameter; nothing here is a
#: FoamCAD invention, which is the whole point of P13 and P14.
DEFAULTS = (
    Setting(
        VIEW_GROUP,
        "String",
        "NavigationStyle",
        "Gui::BlenderNavigationStyle",
        "P14",
        "middle button spins, Shift with it pans, Ctrl with it zooms",
    ),
    Setting(
        VIEW_GROUP,
        "Boolean",
        "ZoomAtCursor",
        True,
        "P14",
        "the wheel zooms toward the point under the cursor",
    ),
    Setting(
        VIEW_GROUP,
        "Integer",
        "RotationMode",
        1,
        "P14",
        "the spin orbits the point under the cursor, not the window centre",
    ),
    Setting(
        SKETCH_GROUP,
        "Boolean",
        "ShowGrid",
        True,
        "P13",
        "a sketch opens onto a grid rather than an empty plane",
    ),
    Setting(
        SNAP_GROUP,
        "Boolean",
        "SnapToGrid",
        True,
        "P13",
        "points land on the grid the sketch is now showing",
    ),
    Setting(
        DRAFT_GROUP,
        "Boolean",
        "alwaysShowGrid",
        False,
        "P13",
        "Draft's working-plane grid appears only when the ribbon's Grid button "
        "asks for it, not through every model in every view (BUG-012)",
        since="r6",
    ),
    Setting(
        PART_GROUP,
        "Float",
        "MeshDeviation",
        0.5,
        "BUG-078",
        "imported assemblies drew 2.3 M triangles at the stock 0.2; 0.5 draws "
        "less than half as many and still reads as smooth",
        since="r7",
    ),
    Setting(
        DOCUMENT_GROUP,
        "Integer",
        "MaxUndoSize",
        DEFAULT_UNDO_DEPTH,
        "BUG-242",
        "a CAD session of 20+ edits lost its earliest undo steps at the stock 20; "
        "the Preferences spin box shows and edits this value",
        since="r8",
    ),
    Setting(
        VIEW_GROUP,
        "String",
        "SavePicture",
        "FramebufferObject",
        "BUG-347",
        "FoamCAD's default screenshot/thumbnail renderer builds a throwaway GL "
        "context; after it, the next rubber-band tool (Box Zoom, Box Selection) "
        "raised 'Access violation'. FoamCAD's own FramebufferObject method renders "
        "into the viewer's context instead",
        since="r9",
    ),
    Setting(
        PART_GROUP,
        "Integer",
        "BackgroundMeshFaces",
        20,
        "BUG-2166",
        "meshing a big boolean result for display froze the window for seconds while "
        "an agent worked; shapes with 20+ faces are meshed on a worker thread instead "
        "(PLAN-019 P4: lowered from 500, the topology copy that precedes the thread costs about 0.23 ms a face). "
        "BUG-4409: 20 is what the offload host sets once it starts; a profile that never started it kept 100, so "
        "opening the drone meshed its 49-face PullResult in one open slice on the GUI thread (a hang dump on ERE-3)",
        since="r18",
        replaces=(100, 500),
    ),
    Setting(
        PART_GROUP,
        "Float",
        "MeshDeviationMaxAbsolute",
        2.0,
        "BUG-2268",
        "the display sag grows with the model's size (BUG-2167). The dents a 2 m drone "
        "showed came from the angle, not the sag (BUG-2276): with the 5 deg angle cap "
        "below, 2 mm draws it smooth for 15 MB of mesh where r11's 0.5 mm took 22 MB",
        since="r12",
        replaces=(5.0, 0.5),
    ),
    Setting(
        PART_GROUP,
        "Float",
        "MeshAngularDeflectionMax",
        5.0,
        "BUG-2268",
        "every object stores its own angular deflection (28.5 deg in older files), "
        "which facets curved bodies; the cap applies at draw time, old files included. "
        "r11's 15 deg still dented a blunt drone nose and every rebuilt object "
        "(BUG-2276); 10 and 8 deg did too, 5 deg did not",
        since="r12",
        replaces=15.0,
    ),
    Setting(
        DOCUMENT_GROUP,
        "Boolean",
        "UseFCBakExtension",
        True,
        "BUG-2271",
        "profiles carried over from older builds kept the numbered backup format "
        "switched on, so every save warned that it is deprecated; the dated "
        ".foamcad.bak name is the default, and a profile still holding the old "
        "choice moves to it",
        since="r13",
        replaces=False,
    ),
    Setting(
        SKETCHER_GROUP,
        "Boolean",
        "LeaveSketchWithEscape",
        False,
        "A3-04",
        "Esc with no tool active left the sketch, so the habit of pressing Esc twice to drop a "
        "tool ended the sketch; Esc now cancels the tool, then clears the selection, and Leave "
        "Sketch leaves (PLAN-021); r15: the stock Sketcher preferences page writes every key on OK, so "
        "a profile saved there held the stock true and r14 skipped it (seen live on build 2); true is "
        "the stock default, not a choice, so it moves to false",
        since="r15",
        replaces=True,
    ),
    Setting(
        DRAFT_GROUP,
        "String",
        "snapModes",
        "101001110111000",
        "A3-20",
        "Draft's default switches on only the master snap lock, so a second line did not snap to "
        "the end of the first; this turns on Lock, Extension, Endpoint, Midpoint, Perpendicular, "
        "Center, Ortho and Intersection (positions as in gui_snapper.Snapper.snaps) (PLAN-021)",
        since="r14",
    ),
    Setting(
        DRAFT_GROUP,
        "String",
        "HatchPatternName",
        "Diagonal4",
        "BUG-2945",
        "the Hatch panel opened on Diamond while DRAFT.HATCH defaults to the diagonal pattern "
        "(Diagonal4), so the same hatch made from the ribbon and from the MCP differed (P24 lane 3-C); "
        "a profile holding Diamond holds the stock default the panel saves on OK, so it moves too",
        since="r16",
        replaces="Diamond",
    ),
    Setting(
        DRAFT_GROUP,
        "Float",
        "HatchPatternScale",
        1.0,
        "BUG-2945",
        "the Hatch panel opened at scale 100 while DRAFT.HATCH defaults to 1, a hundred times denser "
        "or sparser than the MCP route (P24 lane 3-C); the stock 100 the panel saves on OK moves too",
        since="r16",
        replaces=100.0,
    ),
    Setting(
        DRAFT_GROUP,
        "Boolean",
        "ScaleUniform",
        True,
        "BUG-3088",
        "the Scale panel opened with Uniform scaling off, so one typed factor scaled X only while "
        "DRAFT.MODIFY scale is uniform (P24 lane 3-C); the stock false the panel saves moves too",
        since="r16",
        replaces=False,
    ),
    Setting(
        SKETCHER_GROUP,
        "Boolean",
        "AutoRemoveRedundants",
        True,
        "BUG-3786",
        "a symmetry on ends already held horizontal or vertical left a redundancy that took two manual "
        "deletions (BUG-3786); with this on, the Sketcher removes the redundant constraint itself (owner "
        "decision D33, PLAN-027); false is the stock default the Sketcher page saves on OK, so it moves too",
        since="r17",
        replaces=False,
    ),
    Setting(
        VIEW_GROUP,
        "Boolean",
        "UseVBO",
        True,
        "BUG-4500",
        "with the stock false Coin draws every frame in immediate mode: a 2000-body assembly (26.6 M triangles) "
        "took 1.2-1.5 s a frame on ERE-3, so a click's highlight showed a second late; vertex buffers draw it in "
        "80-100 ms. Shared meshes under links with colour overrides, per-face colours, selection and transparency "
        "draw pixel for pixel the same either way (lane K probe 5). Shapes under 2048 triangles keep immediate mode "
        "(such as the 292-triangle bodies of a 400-link scene), and a large shape's buffer is filled in 12 ms "
        "slices over a few frames, drawn in immediate mode until it is complete (SoBrepFaceSet). "
        "A profile holding false keeps it: it is the only way to turn the buffers off",
        since="r19",
    ),
    Setting(
        GENERAL_GROUP,
        "String",
        "AutoloadModule",
        "FoamCADModel",
        "PLAN-034 D4",
        "the default workbench is FoamCAD Model, the workspace a Standard-mode user works in. The stock "
        "default named Part Design, which Standard mode hides; startup and the stock Workbenches page wrote "
        "that name into every profile, so a profile holding it never chose it and moves too",
        since="r20",
        replaces="PartDesignWorkbench",
    ),
)

#: The setter to call for each `kind`, by the name `ParameterGrp` exposes.
SETTERS = {"String": "SetString", "Boolean": "SetBool", "Integer": "SetInt",
           "Float": "SetFloat"}


def settings(item="") -> tuple:
    """The defaults, or just the ones serving one plan item."""
    if not item:
        return DEFAULTS
    return tuple(setting for setting in DEFAULTS if setting.item == item)


def groups() -> tuple:
    """Every parameter group the defaults touch, in the order they are written."""
    seen = []
    for setting in DEFAULTS:
        if setting.group not in seen:
            seen.append(setting.group)
    return tuple(seen)


def existing_names(contents) -> frozenset:
    """The parameter names a `GetContents()` result already holds.

    `GetContents()` returns `None` for an empty group and a list of
    `(kind, name, value)` triples otherwise; both are answered here so the
    caller never has to remember which it got.
    """
    return frozenset(str(row[1]) for row in contents or () if len(row) >= 2)


def existing_values(contents) -> dict:
    """The parameter values a `GetContents()` result holds, by name."""
    return {str(row[1]): row[2] for row in contents or () if len(row) >= 3}


def _replaceable(setting, value) -> bool:
    """True when *value* is the one an earlier revision seeded for this key."""
    if setting.replaces is None or value is None:
        return False
    earlier = setting.replaces if isinstance(setting.replaces, tuple) else (setting.replaces,)
    for seeded in earlier:
        if isinstance(seeded, bool):
            text = str(value).strip().lower()
            if text in ("0", "false", "1", "true"):
                return (text in ("1", "true")) == seeded
            continue
        try:
            if abs(float(value) - float(seeded)) < 1e-9:
                return True
        except (TypeError, ValueError):
            if value == seeded:
                return True
    return False


def pending(present, seeded="", values=None) -> tuple:
    """The settings to write, given the marker and what each group already holds.

    *present* maps a group path to the names that group already has.

    Each setting is seeded once. A profile stamped with a revision gets only
    the settings added after it (`Setting.since`), and a profile stamped with
    the current revision -- or one this module does not know, say from a newer
    FoamCAD -- gets nothing. That is what stops a restart from overwriting a
    choice the user made in FoamCAD's own preferences pages. A key that is
    already present is always skipped: an existing value is somebody's
    setting, whether or not FoamCAD is what they set it in -- unless it still
    holds the value an earlier revision seeded (`Setting.replaces`), which
    *values* (group path -> {name: value}) shows.
    """
    if seeded and seeded not in REVISIONS:
        return ()
    newer = REVISIONS[REVISIONS.index(seeded) + 1:] if seeded else REVISIONS
    have = dict(present or {})
    held = dict(values or {})
    return tuple(
        setting
        for setting in DEFAULTS
        if setting.since in newer
        and (setting.name not in frozenset(have.get(setting.group) or ())
             or _replaceable(setting, (held.get(setting.group) or {}).get(setting.name)))
    )


def describe(plan) -> str:
    """A one-line record of what was seeded, for the startup log.

    It lives here rather than in `Init.py` because building it there would need
    a comprehension, and a comprehension in that file has its own scope -- the
    exact hazard that file's docstring warns about.
    """
    if not plan:
        return "nothing to seed"
    return ", ".join("%s=%s" % (setting.name, setting.value) for setting in plan)


def apply_defaults(paramget, marker, revision=PROFILE_REVISION) -> tuple:
    """Seed the defaults, recording it in *marker*. Returns what it wrote.

    *paramget* is `FoamApp.ParamGet` -- a callable taking a group path -- and
    *marker* is FoamCAD's own group. Both are passed in rather than fetched, so
    this runs against stubs in the tests and against FoamCAD in `Init.py`.

    The marker is stamped whether or not anything was written. A first run on a
    profile that already had every key writes nothing and must still count as
    seeded; otherwise the next launch would try again, and the run after a user
    cleared one key would silently put it back.
    """
    resolved = {}
    for path in groups():
        resolved[path] = paramget(path)
    present = {}
    values = {}
    for path, group in resolved.items():
        contents = group.GetContents()
        present[path] = existing_names(contents)
        values[path] = existing_values(contents)
    plan = pending(present, marker.GetString(SEED_MARKER, ""), values)
    for setting in plan:
        target = resolved[setting.group]
        getattr(target, SETTERS[setting.kind])(setting.name, setting.value)
    marker.SetString(SEED_MARKER, revision)
    return plan


__all__ = [
    "DEFAULTS",
    "DEFAULT_UNDO_DEPTH",
    "DOCUMENT_GROUP",
    "DRAFT_GROUP",
    "GENERAL_GROUP",
    "MARKER_GROUP",
    "PROFILE_REVISION",
    "REVISIONS",
    "SEED_MARKER",
    "SETTERS",
    "SKETCHER_GROUP",
    "SKETCH_GROUP",
    "SNAP_GROUP",
    "Setting",
    "VIEW_GROUP",
    "apply_defaults",
    "describe",
    "existing_names",
    "groups",
    "pending",
    "settings",
]
