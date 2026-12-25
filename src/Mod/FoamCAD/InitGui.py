# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD workbenches (GUI side).

Master Plan 5 requires a focused application shell rather than every FoamCAD
toolbar at once. This file registers the six curated workspaces of 19.1 and
applies the 15.8 mode policy that decides what else is visible.

3.3 governs what this file must NOT do:

    FoamCAD shall not begin by deleting major FoamCAD modelling capabilities.
    Irrelevant workbenches may be hidden from the default FoamCAD workspace,
    but they should not be physically removed.

So this hides; it never removes. Advanced mode brings the native workbenches
back, and FC1 exit criterion 3 -- "advanced FoamCAD capabilities remain
accessible" -- depends on that distinction holding.

FC1 registers the workspaces and proves the shell. The commands inside them
arrive in FC3 (Model), FC4 (Direct Edit), FC5/FC6 (Prepare), FC7 (Named
Regions), FC8 (Parameters), FC9 (Validate and Publish).
"""

import FoamApp
import FoamGui

# BUG-315: cap OCCT's parallel Boolean workers (the core budget by default; FOAMCAD_OCCT_THREADS overrides, 0 = leave alone).
# Flat on purpose (see the note below on exec globals); a failure must never take the workbenches with it.
try:
    from foamcad.cad.occt_threads import cap_occt_threads
    cap_occt_threads()
except Exception as _cap_error:
    FoamApp.Console.PrintWarning("FoamCAD: OCCT thread cap not applied: %s" % _cap_error)

# No module-level constants are referenced from the class bodies below.
# FoamCAD execs this file with separate globals and locals dicts, so a
# name assigned here is invisible inside a class body and raises
# NameError at startup -- taking every FoamCAD workbench with it. The
# same trap is documented in Init.py, which is written flat for the
# same reason.
#
# ---------------------------------------------------------------------------
# Workbench class names are the product's public workspace identifiers.
#
# `Gui::ApplicationPy::sAddWorkbenchHandler` keys the workbench dictionary on
# the Python class's `__name__` verbatim. So the class name below is not an
# internal detail: it is the string that `FoamGui.listWorkbenches()`,
# `activateWorkbench()`, and -- decisively -- branding.xml's `StartWorkbench`
# must all use.
#
# There is exactly one authority for those strings, and it is not this file:
#
#     foamcad/capability/modes.py :: DEFAULT_WORKSPACES = ("FoamCADModel", ...)
#
# which 19.1 makes the list of workbenches visible by default, and which
# `branding.xml` and `Test/fc1_distribution_check.py` already agree with. These
# classes previously carried a `Workbench` suffix that no other declaration in
# the product used, so `StartWorkbench=FoamCADModel` named a workbench that did
# not exist: `StartupPostProcess::activateWorkbench` found it absent from
# `guiApp.workbenches()` and the application landed nowhere. That was FC1 exit
# criterion 2 failing on a six-character mismatch.
#
# Do not reintroduce the suffix to match FoamCAD's native `PartWorkbench`
# convention. The native names are what *their* declarations say; ours are what
# DEFAULT_WORKSPACES says, and one of the two lists has to be followed.
# ---------------------------------------------------------------------------


class _FoamCADWorkbench(FoamGui.Workbench):
    """Base for the curated workspaces (5.1 - 5.6).

    Subclasses declare identity and content; this base owns the shared
    Activated/Deactivated behaviour and the honest-disclosure rule from 3.10.
    """

    #: Capability matrix operation IDs this workspace exposes. Used to decide
    #: what to enable, so availability tracks recorded evidence rather than a
    #: hardcoded list that drifts.
    operation_ids: tuple = ()

    def Initialize(self):
        self._build_ui()

    #: GUI command names for this workspace's toolbar. Empty until the
    #: workspace's FC stage lands: 3.10 forbids advertising commands that do
    #: not exist, so an empty toolbar is the honest state, not an oversight.
    toolbar_commands: tuple = ()

    def _build_ui(self):
        """Populate toolbars and menus."""
        if not self.toolbar_commands:
            return
        try:
            from Gui.commands import register

            register()
            self.appendToolbar(self.MenuText, list(self.toolbar_commands))
            self.appendMenu(self.MenuText, list(self.toolbar_commands))
        except Exception as exc:
            # A workspace that cannot build its toolbar must still load: the
            # user needs the rest of the application, and a hard failure here
            # would take FoamCAD's whole workbench list down with it.
            FoamApp.Console.PrintError(
                "[FoamCAD] could not build %s toolbar: %s\n" % (self.MenuText, exc)
            )

    def Activated(self):
        FoamApp.Console.PrintLog(f"[FoamCAD] workspace activated: {self.MenuText}\n")

    def Deactivated(self):
        pass

    def GetClassName(self):
        return "Gui::PythonWorkbench"

    def uncertified_operations(self):
        """Operations this workspace shows that are not FoamCAD-certified.

        27 names the risk: "Capability is visible but uncertified -> user
        assumes unsupported automation or semantic safety". The UI uses this to
        disclose, per 3.10.
        """
        capabilities = getattr(FoamApp, "__foamcad_capabilities__", None)
        if capabilities is None:
            # No matrix: we cannot prove anything is certified, so we claim
            # nothing is. Failing closed is the only honest option here.
            return list(self.operation_ids)
        return [
            op
            for op in self.operation_ids
            if op in capabilities and not capabilities.get(op).is_certified
        ]


class FoamCADModel(_FoamCADWorkbench):
    """Model workspace (5.1): general CAD construction and parametric modelling.

    The default landing workspace, per branding.xml StartWorkbench. 3.4 makes
    this a first-class journey: a user who only wants to model a part must
    never be forced through the CFD workflow.
    """

    MenuText = "FoamCAD Model"
    ToolTip = "FoamCAD: sketch, solid, and parametric modelling"

    @property
    def toolbar_commands(self):
        from Gui.commands import MODEL_TOOLBAR

        # The document family's share, appended rather than merged into
        # MODEL_TOOLBAR: `commands.py` is shared by every workspace, and the
        # per-family modules exist so a family's work does not queue behind it.
        # A family that fails to import must cost its buttons, not the
        # workspace -- `discover_family_commands` makes the same trade.
        commands = tuple(MODEL_TOOLBAR)
        try:
            from Gui.commands_document import MODEL_DOCUMENT_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] document tools unavailable: %s\n" % (exc,)
            )
        else:
            commands += tuple(MODEL_DOCUMENT_TOOLBAR)

        # §15.9's read models are cross-cutting -- every workspace asks what is
        # in the document and whether it validates -- so they hang off the
        # default landing workspace rather than gaining a sixth workbench of
        # their own. All eleven reach the same Inspect dock, which carries a
        # selector, so one of these buttons is enough to get to any of them.
        try:
            from Gui.commands_query import QUERY_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] query tools unavailable: %s\n" % (exc,)
            )
        else:
            commands += tuple(QUERY_TOOLBAR)
        return commands

    operation_ids = (
        "DOC.CREATE",
        "DOC.IMPORT.STEP",
        "DOC.IMPORT.IGES",
        "DOC.IMPORT.BREP",
        "DOC.IMPORT.STL",
        "DOC.IMPORT.OBJ",
        "DOC.REVISION.CREATE",
        "DOC.REVISION.COMPARE",
        "CAD.ASSEMBLY.PLACE",
        "CAD.SKETCH.CONSTRAIN",
        "CAD.SKETCH.CREATE",
        "CAD.PRIMITIVE.CREATE",
        "CAD.PAD",
        "CAD.POCKET",
        "CAD.REVOLVE",
        "CAD.SWEEP",
        "CAD.LOFT",
        "CAD.BOOLEAN.FUSE",
        "CAD.BOOLEAN.CUT",
        "CAD.FILLET",
        "CAD.CHAMFER",
        "CAD.SHELL",
        "CAD.PATTERN.LINEAR",
        "CAD.MIRROR",
        "CAD.DATUM.CREATE",
        "CAD.DATUM.EDIT",
        "CAD.MEASURE",
        "CAD.DRAFT",
    )


class FoamCADDirectEdit(_FoamCADWorkbench):
    """Direct Edit workspace (5.2): SpaceClaim-like editing.

    2.4 non-goal: SpaceClaim is an interaction benchmark, not a compatibility
    or parity claim, and 2.4 forbids using the comparison as a public claim
    without review. No user-visible string here names it.
    """

    MenuText = "FoamCAD Direct Edit"
    ToolTip = "FoamCAD: select-and-pull direct modelling"

    @property
    def toolbar_commands(self):
        from Gui.commands import DIRECT_TOOLBAR

        commands = tuple(DIRECT_TOOLBAR)
        # The rest of 7's tools live in the direct_edit family module. Wrapped
        # for the same reason `discover_family_commands` is: a family that will
        # not import must cost this workspace its extra buttons, not its
        # existence.
        try:
            from Gui.commands_direct import TOOLBAR as DIRECT_FAMILY_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] direct edit family tools unavailable: %s\n" % (exc,)
            )
        else:
            commands += tuple(DIRECT_FAMILY_TOOLBAR)
        return commands

    operation_ids = (
        "DIRECT.SELECT",
        "DIRECT.SELECT.RULE",
        "DIRECT.PULL.PLANAR",
        "DIRECT.PULL.CYLINDRICAL",
        "DIRECT.PULL.SKETCH_REGION",
        "DIRECT.PULL.EDGE_ROUND",
        "DIRECT.PULL.CONICAL",
        "DIRECT.PULL.REVOLVE",
        "DIRECT.PULL.SWEEP",
        "DIRECT.MOVE.BODY",
        "DIRECT.MOVE.COMPONENT",
        "DIRECT.MOVE.FACE",
        "DIRECT.FILL.HOLE",
        "DIRECT.FILL.ROUND",
        "DIRECT.FILL.LOOP_PATCH",
        "DIRECT.COMBINE.MERGE",
        "DIRECT.COMBINE.SUBTRACT",
        "DIRECT.COMBINE.INTERSECT",
        "DIRECT.SPLIT.BODY",
        "DIRECT.SPLIT.FACE",
        "DIRECT.REPLACE_FACE.ANALYTIC",
        "DIRECT.OFFSET.FACE",
        "DIRECT.SHELL",
        "DIRECT.IMPRINT",
    )


class FoamCADPrepare(_FoamCADWorkbench):
    """Prepare workspace (5.3): simulation-focused geometry preparation."""

    MenuText = "FoamCAD Prepare"
    ToolTip = "FoamCAD: repair, defeature, and build fluid domains"

    @property
    def toolbar_commands(self):
        from Gui.commands import PREPARE_TOOLBAR

        # See FoamCADModel.toolbar_commands: appended, and a broken family
        # costs its own buttons rather than the workspace.
        commands = tuple(PREPARE_TOOLBAR)
        try:
            from Gui.commands_document import PREPARE_DOCUMENT_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] orientation and rule defeaturing unavailable: %s\n" % (exc,)
            )
        else:
            commands += tuple(PREPARE_DOCUMENT_TOOLBAR)
        try:
            from Gui.commands_autoprep import PREPARE_AUTOPREP_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError("[FoamCAD] Auto-Prep unavailable: %s\n" % (exc,))
        else:
            commands += tuple(PREPARE_AUTOPREP_TOOLBAR)
        # The cylindrical and spherical far fields belong beside the box in
        # 5.3's domain group; they are defined in the publish family module
        # because that is where their author owned a file, not because they
        # belong to a different workspace.
        try:
            from Gui.commands_publish import ENCLOSURE_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] cylindrical and spherical enclosures unavailable: %s\n"
                % (exc,)
            )
        else:
            commands += tuple(ENCLOSURE_TOOLBAR)
        return commands

    operation_ids = (
        "PREP.ORIENT_FIX",
        "PREP.DEFEATURE.RULE",
        "PREP.ANALYZE",
        "PREP.HEAL",
        "PREP.SEW",
        "PREP.REMOVE_SMALL",
        "PREP.DEFEATURE.HOLE",
        "PREP.DEFEATURE.FILLET",
        "PREP.AUTO",
        "PREP.FIX",
        "PREP.FILL_HOLES",
        "PREP.FIX_TOPOLOGY",
        "PREP.MESH_TO_SOLID",
        "PREP.PROTECT",
        "PREP.CAP_OPENING",
        "CFD.EXTRACT_INTERNAL",
        "CFD.DETECT_OPENINGS",
        "CFD.ENCLOSURE.BOX",
        "CFD.SUBTRACT_OBSTACLE",
        "CFD.ROTATING_REGION",
        "CFD.POROUS_REGION",
        "CFD.REFINEMENT_VOLUME",
        "CFD.OVERSET_REGION",
    )


class FoamCADNamedRegions(_FoamCADWorkbench):
    """Named Regions workspace (5.4): persistent geometric identities.

    30: naming "shall not be postponed until export" and "shall be present from
    the beginning of the document model".
    """

    MenuText = "FoamCAD Named Regions"
    ToolTip = "FoamCAD: name surfaces, volumes, and interfaces"

    @property
    def toolbar_commands(self):
        from Gui.commands import REGIONS_TOOLBAR

        # The family module's own tools, appended rather than merged into
        # REGIONS_TOOLBAR: `commands.py` is shared by every workspace, and the
        # per-family modules exist so that a family's work does not queue
        # behind it. A family that fails to import must cost its buttons, not
        # the workspace -- `discover_family_commands` makes the same trade for
        # the same reason.
        try:
            from Gui.commands_regions import REGIONS_SEMANTIC_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] Named Regions semantic tools unavailable: %s\n" % (exc,)
            )
            return REGIONS_TOOLBAR
        return tuple(REGIONS_TOOLBAR) + REGIONS_SEMANTIC_TOOLBAR

    operation_ids = (
        "SEM.SURFACE.CREATE",
        "SEM.SURFACE.ADD_MEMBER",
        "SEM.SURFACE.SPLIT",
        "SEM.SURFACE.MERGE",
        "SEM.SURFACE.CLASSIFY",
        "SEM.VOLUME.CREATE",
        "SEM.VOLUME.CLASSIFY",
        "SEM.INTERFACE.CREATE",
        "SEM.RENAME.DISPLAY",
        "SEM.RENAME.EXPORT",
        "SEM.BULK_RENAME",
        "SEM.AUTO_GROUP",
        "SEM.DETECT_OVERLAP",
        "SEM.FIND_UNASSIGNED",
        "SEM.VALIDATE",
        "SEM.REVIEW.LIST",
        "SEM.REVIEW.RESOLVE",
        "SEM.REVIEW.ACCEPT_ALL",
        "SEM.REGIONS.EXPORT_CSV",
        "SEM.REGIONS.IMPORT_CSV",
        "SEM.REMAP",
        "SEM.SUGGEST_NAMES",
        "SEM.RULE.EVALUATE",
        "SEM.SELECTION.SAVE",
    )


class FoamCADParameters(_FoamCADWorkbench):
    """Parameters workspace (5.5): expose and manage geometry variables."""

    MenuText = "FoamCAD Parameters"
    ToolTip = "FoamCAD: register and bind geometry parameters"

    @property
    def toolbar_commands(self):
        # Guarded like every other family, and this one needs it MORE, not
        # less: the Parameters workspace has no commands in the shared
        # `commands.py`, so `commands_param` is the whole toolbar. An
        # unguarded import here would raise inside `Initialize` and take the
        # workspace down rather than leaving it empty -- the difference
        # between a thin toolbar and a workspace the user cannot open at all.
        try:
            from Gui.commands_param import PARAMETERS_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] Parameters tools unavailable: %s\n" % (exc,)
            )
            return ()
        return tuple(PARAMETERS_TOOLBAR)

    operation_ids = (
        "PARAM.REGISTER",
        "PARAM.REGISTER.BATCH",
        "PARAM.RENAME",
        "PARAM.BIND.PROPERTY",
        "PARAM.BIND.SKETCH",
        "PARAM.BIND.SPREADSHEET",
        "PARAM.BIND.DIRECT_EDIT",
        "PARAM.SET",
        "PARAM.REPLACE",
        "PARAM.UNREGISTER",
        "PARAM.UNBIND",
        "PARAM.REGENERATE",
        "PARAM.COMPARE",
        "PARAM.STUDY_CONTRACT",
        "PARAM.CONFIG.ACTIVATE",
        "PARAM.CONFIG.ADD",
        "PARAM.CONFIG.UPDATE",
        "PARAM.CONFIG.DELETE",
        "PARAM.CONFIG.FROM_TABLE",
        "PARAM.STUDY.RUN",
    )


class FoamCADValidatePublish(_FoamCADWorkbench):
    """Validate and Publish workspace (5.6)."""

    MenuText = "FoamCAD Validate and Publish"
    ToolTip = "FoamCAD: validate geometry and export a package"

    @property
    def toolbar_commands(self):
        # This workspace listed eight operations and drew no toolbar at all
        # until the publish family existed: `_build_ui` skips a workspace with
        # no commands, so 5.6 was a name in the workbench list. A family that
        # will not import costs the buttons, not the workspace.
        try:
            from Gui.commands_publish import PUBLISH_TOOLBAR
        except Exception as exc:  # noqa: BLE001
            FoamApp.Console.PrintError(
                "[FoamCAD] publication tools unavailable: %s\n" % (exc,)
            )
            return ()
        return tuple(PUBLISH_TOOLBAR)

    operation_ids = (
        "SEM.VALIDATE",
        "SEM.DETECT_OVERLAP",
        "SEM.FIND_UNASSIGNED",
        "PUB.VALIDATE_PACKAGE",
        "PUB.GENERATE_EXACT",
        "PUB.GENERATE_TESSELLATION",
        "PUB.GENERATE_MANIFEST",
        "PUB.PUBLISH_PACKAGE",
    )


_WORKBENCHES = (
    FoamCADModel,
    FoamCADDirectEdit,
    FoamCADPrepare,
    FoamCADNamedRegions,
    FoamCADParameters,
    FoamCADValidatePublish,
)


def _apply_visibility_policy():
    """Hide non-curated workbenches per the 15.8 mode policy.

    3.3: hide, never remove. A hidden workbench is still loaded, still
    listed by FoamCAD, and still reachable by switching to Advanced mode --
    which is exactly what FC1 exit criterion 3 requires.
    """
    policy = getattr(FoamApp, "__foamcad_policy__", None)
    if policy is None:
        return

    try:
        from Gui.ribbon import apply_workbench_visibility

        disabled = apply_workbench_visibility(policy)
        FoamApp.Console.PrintLog(
            f"[FoamCAD] {policy.mode.value} mode: Workbenches/Disabled contains "
            f"{len(disabled)} workbench(es); selector refreshes from this supported preference\n"
        )
    except Exception as exc:
        # A failure to hide is cosmetic; a failure to start is not.
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] could not apply workbench visibility policy: {exc}\n"
        )


def _register_commands():
    """Register every FoamCAD GUI command at startup, not at first activation.

    `_build_ui` already calls `Gui.commands.register()`, but FoamCAD calls a
    workbench's `Initialize` only when that workbench is *activated*. So until
    a user clicked into a FoamCAD workspace, no `FoamCAD_*` command existed:
    `Gui.runCommand("FoamCAD_Pad")` from a macro raised, Tools > Customize
    listed nothing to bind a shortcut to, and any session that landed in a
    native workbench had a curated command set of size zero.

    That is not lazy loading -- `register()` registers all 59 regardless of
    which workspace asked -- so activation bought nothing and cost the commands
    their availability. Registering here makes the set a property of FoamCAD
    being installed rather than of where the user happened to land.

    Wrapped, and deliberately so: this runs before `addWorkbench`, and an
    uncaught exception here would take every FoamCAD workspace out of the
    workbench list. A missing toolbar is recoverable; a missing product is not.
    """
    # PLAN-016 5.1: the stock 3D menu gets "Use FoamCAD menu". Independent of
    # command registration, and cosmetic if it fails.
    try:
        from Gui.input_context import install_native_menu_return

        install_native_menu_return()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            "[FoamCAD] could not add 'Use FoamCAD menu' to the stock menu: %s\n" % (exc,)
        )
    try:
        from Gui.commands import register

        return register()
    except Exception as exc:
        FoamApp.Console.PrintError(
            "[FoamCAD] could not register GUI commands: %s\n" % (exc,)
        )
        return []


def _install_gui_shell():
    """Install application-lifetime recovery and the approved GUI shell."""
    import time

    # BUG-4459: the watchdog's beat file is written just below; until the first event turn's beat its age is the
    # whole start-up span, so the widget pass logs when it began and what each installer cost
    shell_started = time.perf_counter()
    try:  # PLAN-019 P8: hang containment (dump + keep-waiting/restart question) from the first moment
        from Gui.stall_monitor import start_watchdog

        start_watchdog()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] hang watchdog could not start: {exc}\n"
        )
    try:  # BUG-4455: pivy leaked a Python object for every str field name / node name; pass cached SbNames
        from Gui import coin_names

        coin_names.install()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] Coin name cache not installed: {exc}\n"
        )
    try:  # PLAN-019 rule 3: decode every stock icon before the first paint (BUG-1761)
        from Gui import icon_cache

        stats = icon_cache.warm()
        from Gui.startup_turns import when_usable

        # the 580 stock icons are primed in idle slices once the main window can be used (BUG-4908)
        when_usable(lambda: icon_cache.start_idle_warm(FoamGui.getMainWindow()))
        FoamApp.Console.PrintLog(
            "[FoamCAD] icon plugins primed in %(sync_ms).0f ms\n" % stats
        )
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] icon pre-cache could not run: {exc}\n"
        )
    try:
        from Gui.autosave import install_autosave
        from Gui.recovery_dialog import install_recovery_discovery

        install_autosave()
        install_recovery_discovery()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] recovery services could not start: {exc}\n"
        )
    try:  # BUG-240: offer to recover an interrupted document save
        from Gui.save_recovery import install_save_recovery

        install_save_recovery()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] save recovery could not start: {exc}\n"
        )
    try:  # PLAN-038 F-3-8: a file with an earlier stage left visible beside the finished body
        from Gui.left_shown_notice import install as install_left_shown

        install_left_shown()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] the notice for stages left visible could not start: {exc}\n"
        )
    try:  # PLAN-038 F-3-10: the length of a pad that ends at a body is read-only in the stock editor and panel
        from Gui.body_limit_lock import install as install_length_lock

        install_length_lock()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] the length of a pad that ends at a body will not be locked: {exc}\n"
        )
    try:  # PLAN-016 4.1: faces hidden by CAD.VISIBILITY.FACES, mirrored into the 3D view
        from Gui.face_hide import install as install_face_hide

        install_face_hide()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] hidden faces will not show in the view: {exc}\n"
        )
    try:  # PLAN-028 A4/A5: textures and the dynamic grid show as soon as a document is open
        from Gui.scene_fx.texture_view import install as install_textures
        from Gui.scene_fx.grid_view import install as install_grid

        install_textures()
        install_grid()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] textures and the dynamic grid will not show in the view: {exc}\n"
        )
    try:  # PLAN-015 M4: bounding boxes while the camera moves in a model of thousands of bodies
        from Gui.interaction_lod import install as install_interaction_lod

        install_interaction_lod()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] fast orbit for large models could not start: {exc}\n"
        )
    try:  # BUG-1673: one merged draw for an assembly of hundreds of lightweight occurrences
        from Gui.lightweight_draw import install as install_lightweight_draw

        install_lightweight_draw()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] the merged draw of lightweight occurrences could not start: {exc}\n"
        )
    try:  # PLAN-028: Display > Scene -- scene lights, shadows, catcher, AO, light gizmos and the light card
        from Gui.scene_fx import install as install_scene_display

        install_scene_display()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] scene lights and viewport effects will not show in the view: {exc}\n"
        )
    try:  # BUG-1010: legacy SpaceMouse fallback when a 3D mouse is plugged in but 3DxWare is not installed
        from Gui.spacemouse import apply_startup as apply_spacemouse

        apply_spacemouse()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] SpaceMouse check could not run: {exc}\n"
        )
    try:  # PLAN-028 PC (SM04, SM05): rotate around the selection and the sketch rotation lock, if left on
        from Gui.spacemouse_services import install as install_spacemouse_services

        install_spacemouse_services()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] SpaceMouse options could not start: {exc}\n"
        )
    try:  # automatic agent sessions, the app endpoint, FOAMCAD_AGENT_SESSION
        from Gui.agent_session import install_agent_access

        install_agent_access()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] agent access could not start: {exc}\n"
        )
    try:  # BUG-4907: a tab of Erevnaa.AI (EREVNAA_TAB_ID, EREVNAA_TAB_DIR); nothing without it
        from Gui.host_tab import install as install_host_tab

        install_host_tab()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] the Erevnaa.AI tab could not start: {exc}\n"
        )
    try:  # foreign model files from Open/Import buttons and drops go through the facade (P7-NAT)
        from Gui.open_router import install_open_router

        install_open_router()
    except Exception as exc:
        FoamApp.Console.PrintWarning(
            f"[FoamCAD] open router could not start: {exc}\n"
        )

    # Each widget installs independently, and a failure is retried rather than
    # abandoned.
    #
    # Both properties were learned the hard way from one shared `try` around
    # six sequential installs. The Structure dock hosts FoamCAD's own
    # `Gui::TreeWidget`, so it needs the native Model dock to exist; on
    # `singleShot(0)` the event loop can turn before the main window has
    # finished building its docks, and the resulting RuntimeError skipped the
    # four installs that followed it. The application then started with a
    # ribbon and none of its panels -- from a timing race, in code where every
    # installer works correctly when called.
    #
    # So: isolate (one failure costs one widget), retry (a dock that is merely
    # late gets picked up on a later turn), and report only what is still
    # missing once the retries are spent -- silence would hide the same race.
    installed = set()
    # Nested, not module level: FoamCAD execs this file with separate globals
    # and locals, so a module-level helper is a NameError inside a function.
    waited = []

    def _retry_on_workbench(retry):
        """Run *retry* once on the next workbench activation; False if impossible."""
        if waited:
            return False  # already waited for one activation; report what is left
        try:
            from PySide import QtCore

            window = FoamGui.getMainWindow()

            def fire(_name=None):
                try:
                    window.workbenchActivated.disconnect(fire)
                except Exception:  # noqa: BLE001
                    pass
                QtCore.QTimer.singleShot(0, retry)

            # Gui::MainWindow's own signal, as Tux/PersistentToolbarsGui uses it.
            window.workbenchActivated.connect(fire)
        except Exception:  # noqa: BLE001 - no signal to wait on
            return False
        waited.append(fire)
        return True

    def install_widgets(attempt=0):
        specs = (
            # BUG-4100: first, while the window holds few widgets. A window setStyleSheet repolishes the whole
            # tree (~0.3 s once the docks are built); the docks built after it are polished with the block anyway.
            ("checkbox contrast", "Gui.dock_style", "install_checkbox_contrast"),
            ("ribbon", "Gui.ribbon", "install_ribbon"),
            ("structure", "Gui.structure", "install_structure"),
            ("tool guides", "Gui.toolguides", "install_tool_guides"),
            ("mini-toolbar", "Gui.minibar", "install_minibar"),
            ("ruler", "Gui.ruler", "install_ruler"),
            ("status bar", "Gui.statusbar", "install_statusbar"),
            ("preview primer", "Gui.preview_jobs", "install_primer"),
            # After the status bar, and deliberately: the armed-tool machinery reads the
            # status bar's selection filter and writes its prompt, so it goes
            # up after the widget it talks to. The retry loop makes the order
            # a preference rather than a dependency -- it installs on a later
            # turn if the status bar was late -- but installing it first would
            # spend a retry on every start for no reason.
            ("tool modes", "Gui.toolmode", "install_tool_mode"),
            # After the tool modes for the same reason: the gesture layer asks
            # `toolmode.armed()` whether a tool owns the click before it gives
            # that click a second meaning.
            ("gestures", "Gui.gestures", "install_gestures"),
            ("suggestions", "Gui.panel_suggest", "install_suggestions"),
            ("theme lines", "Gui.theme_lines", "install_theme_lines"),
            ("report cap", "Gui.commands_support", "install_report_cap"),  # BUG-203
            # PLAN-021 2D.2a: the application's worker pool and its warmer, so at least two workers already hold
            # each open document before the first routed command. BUG-4522: last, in a turn of its own: the pool's
            # threads slowed the light installers that ran after it, and the work it queues delayed their turn.
            ("workers", "Gui.job_host", "install_workers"),
        )
        if "visibility" not in installed:
            try:
                from Gui.ribbon import apply_workbench_visibility

                apply_workbench_visibility(
                    getattr(FoamApp, "__foamcad_policy__", None)
                )
                installed.add("visibility")
            except Exception as exc:  # noqa: BLE001
                FoamApp.Console.PrintWarning(
                    f"[FoamCAD] workbench visibility policy deferred: {exc}\n"
                )

        # BUG-4459: the installers over several event turns (Gui.startup_turns), not all of them in one ~2 s turn.
        # BUG-4509: the light ones share a short turn; the ribbon and the workers (~285 and ~55 ms) keep their own.
        # BUG-4522: fixed turns (TURN_STARTS), not a time share: the same four turns on every start.
        from Gui.startup_turns import TURN_STARTS, run_one_per_turn

        try:
            from PySide import QtCore

            def schedule(fn):
                QtCore.QTimer.singleShot(0, fn)
        except Exception:  # noqa: BLE001 - no event loop: in a row, as before

            def schedule(fn):
                fn()

        def step(module_name, function_name):
            return lambda: getattr(__import__(module_name, fromlist=[function_name]), function_name)()

        todo = [(label, step(module_name, function_name)) for label, module_name, function_name in specs
                if label not in installed]
        began, waits = time.perf_counter(), []
        run_one_per_turn(todo, schedule, lambda results: widgets_done(attempt, began, results, waits),
                         starts=TURN_STARTS, waits=waits)

    def widgets_done(attempt, began, results, waits=()):
        pending = []
        for label, exc, _ms, _turn in results:
            if exc is None:
                installed.add(label)
            else:
                pending.append((label, exc))
        if attempt == 0:  # BUG-4459: the durations, not where a 2 s snapshot happened to land
            turns = []  # BUG-4509: the installers of each turn, so a shared turn's length can be read
            for label, _exc, ms, number in results:
                if not turns or turns[-1][0] != number:
                    turns.append((number, []))
                turns[-1][1].append("%s %.0f" % (label, ms))
            FoamApp.Console.PrintLog(
                "[FoamCAD] start-up widgets: pass began %.0f ms after the hang watchdog started and took %.0f ms "
                "over %d event turns (installer ms, turns split by |): %s; waits before turns 2-%d: %s ms\n"
                % ((began - shell_started) * 1000.0, (time.perf_counter() - began) * 1000.0, len(turns),
                   " | ".join(", ".join(items) for _number, items in turns), len(turns),
                   " | ".join("%.0f" % ms for ms in waits))  # BUG-4522: what other events added to the span
            )
            FoamGui.__foamcad_shell_ready__ = True  # every installer has had its turn (gui_evidence waits for it)
            try:  # M7: a hosted start-up (EREVNAA_HOSTED) waits for this behind the splash before it shows
                FoamGui.getMainWindow().setProperty("foamcadShellReady", True)
            except Exception:  # noqa: BLE001 - no main window: nothing waits
                pass

        if not pending:
            return
        if attempt < 20:
            try:
                from PySide import QtCore

                QtCore.QTimer.singleShot(
                    250, lambda: install_widgets(attempt + 1)
                )
                return
            except Exception:  # noqa: BLE001 - no event loop to retry on
                pass
        # A widget that needs a workbench (the Structure dock hosts the native
        # Model dock, which exists only once one is active) is installed when
        # the next workbench activates rather than abandoned (P2 #27).
        if _retry_on_workbench(lambda: install_widgets(16)):
            return
        for label, exc in pending:
            FoamApp.Console.PrintError(
                f"[FoamCAD] {label} could not be installed: {exc}\n"
            )

    FoamGui.__foamcad_shell_ready__ = False  # BUG-4459: set when every widget installer has had its turn
    try:
        from PySide import QtCore

        QtCore.QTimer.singleShot(0, install_widgets)
    except Exception:
        install_widgets()


try:  # BUG-114: before the Gui imports below, so none of them is re-read from source
    from Gui.import_warmup import mark_every_import, mark_foamcad_modules

    mark_foamcad_modules()
    mark_every_import()  # BUG-4411: nor any other module imported from here on (Draft, Part, the stdlib...)
except Exception as _warmup_error:
    FoamApp.Console.PrintLog(f"[FoamCAD] import warm-up skipped: {_warmup_error}\n")

try:
    from Gui.icon_map import ensure_stock_resources

    _RESOURCE_IMPORT_FAILURES = ensure_stock_resources()
    if _RESOURCE_IMPORT_FAILURES:
        FoamApp.Console.PrintLog(
            "[FoamCAD] optional stock icon resources unavailable: %s\n"
            % ", ".join(_RESOURCE_IMPORT_FAILURES)
        )
except Exception as _resource_error:
    FoamApp.Console.PrintWarning(
        f"[FoamCAD] stock icon resources could not be initialized: {_resource_error}\n"
    )

try:  # BUG-4389: the ribbon's ~600 icon files are opened off the GUI thread before the ribbon opens them again
    from Gui.icon_cache import prefetch_files

    prefetch_files()
except Exception as _icon_prefetch_error:
    FoamApp.Console.PrintLog(f"[FoamCAD] icon prefetch skipped: {_icon_prefetch_error}\n")

_COMMANDS = _register_commands()

try:  # BUG-369: first-use imports (pivy.coin, the Assembly module) paid in idle slices, not on first use
    from Gui.import_warmup import warm_first_use, warm_material_manager
    from Gui.startup_turns import when_usable as _when_usable  # BUG-4908: not while the window is coming up

    _when_usable(lambda _warm=warm_first_use, _next=_when_usable: _warm(schedule=lambda _ms, step: _next(step)))
    _when_usable(warm_material_manager)  # BUG-4485: off the first open
except Exception as _first_use_error:
    FoamApp.Console.PrintLog(f"[FoamCAD] first-use warm-up skipped: {_first_use_error}\n")

try:  # BUG-4059: the texture gallery is drawn by a worker once start-up is done, never on the GUI thread on first use
    from PySide import QtCore as _QtCore
    from foamcad.scene import textures as _textures

    _QtCore.QTimer.singleShot(_textures.WARM_AFTER_MS, _textures.warm_gallery)
except Exception as _gallery_error:
    FoamApp.Console.PrintLog(f"[FoamCAD] texture gallery warm-up skipped: {_gallery_error}\n")

try:
    from Gui.icon_map import icon_path

    for _workbench, _icon_key in (
        (FoamCADModel, "body"),
        (FoamCADDirectEdit, "pull"),
        (FoamCADPrepare, "refinement"),
        (FoamCADNamedRegions, "namevol"),
        (FoamCADParameters, "paramspanel"),
        (FoamCADValidatePublish, "publish"),
    ):
        _workbench.Icon = icon_path(_icon_key)
except Exception as _icon_error:
    FoamApp.Console.PrintWarning(
        f"[FoamCAD] workbench icons could not be resolved: {_icon_error}\n"
    )

_apply_visibility_policy()

for _workbench in _WORKBENCHES:
    FoamGui.addWorkbench(_workbench())

_install_gui_shell()

FoamApp.Console.PrintLog(
    f"[FoamCAD] {len(_COMMANDS)} curated commands registered\n"
)

FoamApp.Console.PrintLog(
    f"[FoamCAD] {len(_WORKBENCHES)} curated workspaces registered\n"
)
