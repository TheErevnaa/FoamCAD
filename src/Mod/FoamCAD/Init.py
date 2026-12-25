# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD module initialization (App side).

FoamCAD executes this for every module at startup, in both GUI and console
runs. It must stay headless-safe: no FoamGui import, no Qt, nothing slow.

Architecture Contract 7: the foamcad package never imports the Gui side. This
file is the App-side entry point, so it holds that line for the whole module.

Two properties of this file are dictated by how FoamCAD runs it, not by taste:

  * It is flat top-level code with no helper functions. FoamCAD execs Init.py
    with separate globals and locals dicts, so a function defined here cannot
    see another function defined here: calling one raises NameError during
    startup and the module silently fails to initialise. No other FoamCAD
    module defines helpers in its Init.py either.

  * It never touches __file__ or sys.path. __file__ is undefined in that exec
    context, and FoamCAD already places every Mod/<name> directory on sys.path,
    which is how `import foamcad` resolves.

Both were found by running against the real 1.1.1 baseline; both failed
silently before that.
"""

import FoamApp

# --------------------------------------------------------------------------
# Library precedence
#
# A distribution ships its own Qt, its own PySide6, and its own OCCT. If a
# user's globally pip-installed package precedes them on sys.path, it wins --
# and a PySide6 built against a different Qt minor version fails with
# "DLL load failed while importing QtCore: The specified procedure could not be
# found", which names neither the package nor the conflict.
#
# So the distribution's own site-packages is moved to the front. Note what this
# does NOT do: it does not remove the user's paths. Their packages stay
# importable; ours simply win where both provide the same module, which is the
# only sane precedence for a bundled runtime.
#
# This must run before anything imports PySide6. Init.py is executed during
# module discovery, ahead of any workbench, which is why it lives here rather
# than in InitGui.py.
# --------------------------------------------------------------------------

import os
import sys
import sysconfig

# ``sysconfig`` describes the Python used to *link the build*.  In a staged
# Windows distribution that can differ from the runtime environment beside
# ``Library/bin``.  Trusting it selected PySide 6.11 from the build interpreter
# over the staged Qt/PySide 6.8 pair and made the GUI unloadable.  Locate the
# packaged environment first; retain sysconfig as the source-tree fallback.
_site_candidates = []
# BUG-4595: an unpacked bundle carries its runtime in <home>/Lib/site-packages and has no Library/bin, so the
# PATH scan below found only an unrelated conda install (Anaconda's Python 3.11 packages ahead of the bundle's
# 3.14 ones: NumPy and QtCore failed to import). The installation's own runtime is tried first.
try:
    _site_candidates.append(os.path.join(FoamApp.getHomePath(), "Lib", "site-packages"))
except Exception:
    pass
_runtime_paths = list(sys.path) + os.environ.get("PATH", "").split(os.pathsep)
for _entry in _runtime_paths:
    _path = os.path.normpath(_entry)
    if (
        os.path.basename(_path).lower() == "bin"
        and os.path.basename(os.path.dirname(_path)).lower() == "library"
    ):
        _runtime_root = os.path.dirname(os.path.dirname(_path))
        _site_candidates.append(os.path.join(_runtime_root, "Lib", "site-packages"))
_site_candidates.append(sysconfig.get_paths().get("purelib"))
_own_site = next(
    (
        _candidate for _candidate in _site_candidates
        if _candidate
        and os.path.isdir(os.path.join(_candidate, "PySide6"))
    ),
    sysconfig.get_paths().get("purelib"),
)

# Only the environment that actually supplies our PySide6 may contribute a DLL
# search directory.  The `Library/bin` shape above is the ordinary conda layout,
# so PATH on a developer machine matches it for every unrelated conda install as
# well -- an Anaconda in the user profile, most commonly.  Registering those too
# put a foreign `libexpat.dll` ahead of the interpreter's own dependency and
# `import pyexpat` began failing with a bad-image error, which took XML parsing,
# branding.xml and the Draft workbench down with it.  Adding one directory, from
# the environment we already selected, keeps the staged Qt loadable without
# lending the search path to whatever else is installed.
if hasattr(os, "add_dll_directory") and _own_site:
    _own_bin = os.path.join(
        os.path.dirname(os.path.dirname(_own_site)), "Library", "bin"
    )
    if os.path.isdir(_own_bin):
        _handles = getattr(FoamApp, "__foamcad_dll_dirs__", [])
        if _own_bin not in [getattr(_handle, "path", None) for _handle in _handles]:
            _handles.append(os.add_dll_directory(_own_bin))
            FoamApp.__foamcad_dll_dirs__ = _handles
if _own_site and os.path.isdir(_own_site):
    _normalised = os.path.normcase(os.path.normpath(_own_site))
    _foreign = []
    _mine = []
    for _entry in sys.path:
        if os.path.normcase(os.path.normpath(_entry)) == _normalised:
            _mine.append(_entry)
        else:
            _foreign.append(_entry)
    if not _mine:
        # A staged FoamCAD executable contributes Library/bin and Mod paths,
        # but not necessarily the environment's Lib/site-packages.  Add the
        # resolved runtime site explicitly before any workbench imports Qt.
        _mine.append(_own_site)

    if _mine and sys.path and os.path.normcase(
        os.path.normpath(sys.path[0])
    ) != _normalised:
        # Only reorder if something actually precedes us; otherwise leave
        # sys.path exactly as FoamCAD built it.
        _shadowing = [
            _entry
            for _entry in _foreign
            if os.path.isdir(os.path.join(_entry, "PySide6"))
        ]
        if _shadowing:
            FoamApp.Console.PrintWarning(
                "[FoamCAD] a PySide6 outside this installation precedes it on "
                "sys.path: %s\n"
                "[FoamCAD] moving the bundled libraries ahead of it so the "
                "bundled Qt is used. The other packages remain importable.\n"
                % _shadowing[0]
            )
        sys.path[:] = _mine + _foreign


# --------------------------------------------------------------------------
# Preferences (15.8)
#
# Defaults are the safest cell of the policy table: Standard profile, Standard
# mode, curated workspaces, no unrestricted Python. Advanced and Developer are
# opt-in, deliberately.
# --------------------------------------------------------------------------

_params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")

if not _params.GetString("BuildProfile"):
    _params.SetString("BuildProfile", "standard")
if not _params.GetString("OperatingMode"):
    _params.SetString("OperatingMode", "standard")

_profile = _params.GetString("BuildProfile", "standard")
_mode = _params.GetString("OperatingMode", "standard")

# --------------------------------------------------------------------------
# Seeded defaults (R5 P13, P14)
#
# SpaceClaim's mouse -- middle button spins, Shift with it pans, the wheel
# zooms toward the cursor -- and a sketch that opens onto a grid that points
# snap to. FoamCAD reads a parameter for each of those and ships every one of
# them set the other way. foamcad.support.defaults says which parameters,
# which plan item each serves, and why.
#
# Seeded once. Init.py runs at every launch, and re-applying them on each
# start would quietly undo whatever the user chose in FoamCAD's own
# preferences pages -- so a marker in FoamCAD's own group records that it has
# happened, and a key already present in a target group is left alone even on
# the first run.
#
# One call, because this file cannot define helpers (see the docstring):
# ParamGet itself is passed in, the same way the crash reporter's App-side
# values are.
# --------------------------------------------------------------------------

try:
    from foamcad.support.defaults import apply_defaults, describe

    _seeded = apply_defaults(FoamApp.ParamGet, _params)
    if _seeded:
        FoamApp.Console.PrintLog(
            "[FoamCAD] defaults seeded: %s\n" % describe(_seeded)
        )
except Exception as _exc:
    # These are comforts, not capabilities. Defaults that cannot be written
    # must leave the user on FoamCAD's own, not on no application.
    FoamApp.Console.PrintWarning(
        "[FoamCAD] defaults not seeded: %s\n" % _exc
    )

# --------------------------------------------------------------------------
# Operating policy (15.8, 19.5, 21.4)
# --------------------------------------------------------------------------

try:
    from foamcad.capability import BuildProfile, OperatingMode, resolve

    FoamApp.__foamcad_policy__ = resolve(BuildProfile(_profile), OperatingMode(_mode))
    FoamApp.Console.PrintLog(
        "[FoamCAD] policy resolved: profile=%s mode=%s\n"
        % (
            FoamApp.__foamcad_policy__.profile.value,
            FoamApp.__foamcad_policy__.mode.value,
        )
    )
except Exception as _exc:
    # A bad profile/mode pair in saved preferences must not brick startup, but
    # it must also not silently run under a policy nobody chose.
    FoamApp.Console.PrintWarning(
        "[FoamCAD] cannot resolve operating policy (profile=%r, mode=%r): %s\n"
        "[FoamCAD] falling back to Standard profile in Standard mode.\n"
        % (_profile, _mode, _exc)
    )
    try:
        from foamcad.capability import default_policy

        FoamApp.__foamcad_policy__ = default_policy()
    except Exception as _exc2:
        FoamApp.Console.PrintError("[FoamCAD] operating policy unavailable: %s\n" % _exc2)
        FoamApp.__foamcad_policy__ = None

# --------------------------------------------------------------------------
# Capability registry (15.6)
# --------------------------------------------------------------------------

try:
    from foamcad.capability import registry

    FoamApp.__foamcad_capabilities__ = registry()
    FoamApp.Console.PrintLog(
        "[FoamCAD] capability matrix loaded: %d operations\n"
        % len(FoamApp.__foamcad_capabilities__)
    )
except Exception as _exc:
    # 3.10 forbids presenting uncertified capability as certified. With no
    # matrix we cannot tell the difference, so the GUI degrades to showing
    # nothing as certified rather than guessing.
    FoamApp.Console.PrintWarning(
        "[FoamCAD] capability matrix unavailable: %s\n"
        "[FoamCAD] operations will be reported as uncertified until it loads.\n" % _exc
    )
    FoamApp.__foamcad_capabilities__ = None

# --------------------------------------------------------------------------
# Crash diagnostics (FC1 deliverable, WP-A5)
#
# Reports go beside the log, under the user directory, which is already branded
# (getUserAppDataDir() is .../FoamCAD/). A report names the version, the
# policy, the traceback -- and where each shipped library actually loaded from,
# which is the fact that made this distribution's worst bug expensive.
#
# The environment is assembled at crash time, never here: at startup nothing
# has imported PySide6 yet, and this file must not be the thing that does. See
# foamcad/support/runtime.py.
#
# Note the flat call. No helper is defined in this file -- FoamCAD execs it
# with separate globals and locals, so a function written here cannot see
# anything else written here (see this module's docstring). Every closure lives
# in foamcad.support, where scoping works.
# --------------------------------------------------------------------------

try:
    import os as _os

    from foamcad.support import install_excepthook

    _diagnostics_dir = _os.path.join(FoamApp.getUserAppDataDir(), "Diagnostics")

    install_excepthook(
        FoamApp.ConfigDump(),
        _diagnostics_dir,
        # FoamCAD's home only. install_excepthook adds the Python prefix and
        # site-packages itself: a distribution spans both, and in a build tree
        # they are not even siblings, so checking against the binary's home
        # alone would report the bundled PySide6 as foreign every time.
        install_roots=(FoamApp.getHomePath(),),
        user_dir=FoamApp.getUserAppDataDir(),
        # ConfigDump reports LoggingFile as '' when the binary was started
        # without --write-log. Saying "(none configured)" in a report is more
        # use than a blank: it tells the reader why there is no log to ask for.
        log_file=FoamApp.ConfigDump().get("LoggingFileName", ""),
        profile=_profile,
        mode=_mode,
        # A bound method, never a lambda. A lambda written in this file would
        # be called at crash time and might not resolve `FoamCAD` from the exec
        # globals — the crash reporter would then crash, which is the one thing
        # it may not do. `install_excepthook` hands this a finished message.
        announce=FoamApp.Console.PrintError,
    )
    FoamApp.Console.PrintLog(
        "[FoamCAD] crash diagnostics installed: %s\n" % _diagnostics_dir
    )
except Exception as _exc:
    # Diagnostics are a convenience. Failing to install them must never be the
    # reason a user cannot start the product they were going to diagnose.
    FoamApp.Console.PrintWarning(
        "[FoamCAD] crash diagnostics unavailable: %s\n" % _exc
    )

# --------------------------------------------------------------------------
# Native crash log (IF-09)
#
# The excepthook above only sees Python exceptions. A segfault in OCCT or Coin
# kills FoamCADCmd and the GUI alike with nothing written anywhere, so
# faulthandler dumps the Python stack (on Windows the faulting thread's only,
# BUG-3850) to Diagnostics/fault.log when
# the process dies on a fatal signal. The file object is kept on the FoamCAD
# module: faulthandler writes to its descriptor, which must stay open. The log
# restarts once it passes 1 MB so launches cannot grow it without bound, after
# a copy to fault.log.1 so another process's crash stack survives (BUG-102);
# each launch writes one header line so a dump can be matched to its process.
#
# Nothing leaves the machine. An opt-in crash bundle (zip this log, the newest
# Diagnostics report and the FoamCAD log for the user to attach) is not built.
# --------------------------------------------------------------------------

try:
    import faulthandler as _faulthandler
    import os as _os
    import time as _time

    from foamcad.support.diagnostics import fault_log_all_threads as _fault_log_all_threads
    from foamcad.support.diagnostics import open_fault_log as _open_fault_log
    from foamcad.support.diagnostics import watch_fault_log as _watch_fault_log

    _fault_dir = _os.path.join(FoamApp.getUserAppDataDir(), "Diagnostics")
    _fault_path = _os.path.join(_fault_dir, "fault.log")
    FoamApp.__foamcad_fault_log__ = _open_fault_log(_fault_dir)
    FoamApp.__foamcad_fault_log__.write(
        "--- FoamCAD start pid=%d %s argv=%r\n"
        % (_os.getpid(), _time.strftime("%Y-%m-%d %H:%M:%S"), sys.argv[:3])
    )
    FoamApp.__foamcad_fault_log__.flush()
    if sys.platform == "win32":
        # BUG-2299: Application::init's SIGSEGV handler throws a C++ exception from inside the CRT's
        # exception filter. An access violation nothing else handled then ended in std::terminate ->
        # abort (exit 3, a dump labelled SIGABRT) instead of the crash filter, and where a catch (...)
        # frame took the throw the dead process lived on. With the default action the fault reaches
        # FoamCAD.exe's crash filter (dump, fault.log line, exit 0xC0000005); faulthandler, enabled
        # below, chains to this default after writing the Python stacks.
        import signal as _signal

        _signal.signal(_signal.SIGSEGV, _signal.SIG_DFL)
    _faulthandler.enable(file=FoamApp.__foamcad_fault_log__, all_threads=_fault_log_all_threads(sys.platform))
    _watch_fault_log(FoamApp.__foamcad_fault_log__, _fault_path, _faulthandler.disable)
    FoamApp.Console.PrintLog("[FoamCAD] native crash log: %s\n" % _fault_path)
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] native crash log unavailable: %s\n" % _exc)

# FoamCAD.exe writes a minidump per native crash to the same folder
# (crash-<pid>-<time>.dmp, src/Main/MainGui.cpp, BUG-100) and notes it in
# fault.log; keep only the newest few.
try:
    from foamcad.support.diagnostics import CRASH_DUMP_KEEP as _DUMP_KEEP
    from foamcad.support.diagnostics import prune_crash_dumps as _prune_crash_dumps

    _prune_crash_dumps(
        os.path.join(FoamApp.getUserAppDataDir(), "Diagnostics"),
        FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").GetInt(
            "CrashDumpsKept", _DUMP_KEEP),
    )
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] crash dump pruning failed: %s\n" % _exc)

# --------------------------------------------------------------------------
# Merged Bodies (CAD.BODY.MERGE)
#
# A merged Body's Placement set outside the facade -- a headless script, the
# property editor -- carries its merged tool Bodies along at once, in the
# same transaction. App-side so FoamCADCmd gets it too; the GUI only tells it
# when to stay out of the way (Gui/history_observer.py).
# --------------------------------------------------------------------------

try:
    from foamcad.cad.merge_observer import install as _install_merge_observer

    _install_merge_observer()
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] merge observer unavailable: %s\n" % _exc)

# An applied exploded assembly state is re-applied after the assembly re-solves
# on recompute (BUG-067); App-side so FoamCADCmd and the GUI behave alike.
try:
    from foamcad.cad.assembly_configs import install as _install_exploded_observer
    from foamcad.cad.assembly_scale import install as _install_suppressed_observer

    _install_exploded_observer()
    _install_suppressed_observer()
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] exploded-state observer unavailable: %s\n" % _exc)

# F-10-3: face colours and hidden faces are stored by number; they follow their face when an edit numbers the faces
# anew. App-side so FoamCADCmd, a worker and the GUI behave alike.
try:
    from foamcad.cad.face_values import install as _install_face_values

    _install_face_values()
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] face colours will not follow their faces: %s\n" % _exc)

# PLAN-034 R4b: a file saved before the material library names a material of the earlier table; on open each
# such part gets its library id once, and the mapping (with every density that changed) goes to the Report view.
try:
    from foamcad.cad.material_names import install as _install_material_mapping

    _install_material_mapping()
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] material name mapping unavailable: %s\n" % _exc)

# F-1-4: the state of every document's file is noted, so that a save sees when another window or program wrote it.
try:
    from foamcad.support.file_stamps import install as _install_file_stamps

    _install_file_stamps(FoamApp)
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] files changed by other programs are not noticed: %s\n" % _exc)

# BUG-5054: a file saved up to 1.1.6 can hold shapes whose element names nobody can read, so that the next edit loses
# the rounds on them; on open those shapes, and only those, are computed again.
try:
    from foamcad.cad.name_repair import install as _install_name_repair

    _install_name_repair()
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] repair of element names unavailable: %s\n" % _exc)

# Ribbon extension load gate (ISSUE-27). Add-ons unticked in Preferences >
# FoamCAD > Add-ons (the "Disabled extensions" setting) get FoamCAD's own --disable-addon treatment
# for their GUI side: FoamGuiInit reads DisabledAddons per add-on, after
# every Init.py has run, so the add-on's InitGui.py -- where it builds its UI
# and registers ribbon tabs -- never runs. Only folders in the user's Mod
# directory are matched (never FoamCAD or a built-in module); the match ignores
# case because extension IDs are lower case. Its App-side Init.py, which ran
# before this list could be read, is not stopped.
try:
    # Plain loops: Init.py runs with separate globals and locals, so a
    # comprehension (its own scope on Python 3.11) cannot see these names.
    _disabled = set()
    for _name in FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Extensions").GetString(
            "Disabled", "").replace(",", ";").split(";"):
        if _name.strip() and _name.strip().lower() != "foamcad":
            _disabled.add(_name.strip().lower())
    _user_mod = os.path.join(FoamApp.getUserAppDataDir(), "Mod")
    # PLAN-034 R3b: an add-on whose removal waited for this start (its files were in use) is deleted now;
    # one that is still in use stays scheduled and its GUI is not loaded.
    # An update that waited for this start takes its place now.
    from foamcad.addons import apply_pending as _apply_pending_addons, note_start as _note_addons
    for _name in _apply_pending_addons(_user_mod):
        _disabled.add(_name.lower())
    _note_addons(_user_mod, getattr(FoamApp, "__ModDirs__", ()),
                 _disabled.union(FoamApp.ConfigGet("DisabledAddons").split(";")))
    if _disabled and os.path.isdir(_user_mod):
        _gated = []
        for _folder in os.listdir(_user_mod):
            if _folder.lower() in _disabled and os.path.isdir(os.path.join(_user_mod, _folder)):
                _gated.append(_folder)
        _current = FoamApp.ConfigGet("DisabledAddons").split(";")
        for _folder in _gated:
            if _folder not in _current:
                _current.append(_folder)
        if _gated:
            FoamApp.ConfigSet("DisabledAddons", ";".join(_name for _name in _current if _name))
            FoamApp.Console.PrintLog("[FoamCAD] add-ons disabled in preferences: %s\n" % ", ".join(_gated))
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] extension load gate unavailable: %s\n" % _exc)

# BUG-4908: before the first workbench's InitGui.py imports PySide, whose import hook reads the whole source of each
# module it has not met (the 39 MB Arch_rc.py and 27 MB Draft_rc.py among them).
try:
    from foamcad.support.import_marks import install_marker as _install_marker

    _install_marker()
except Exception as _exc:
    FoamApp.Console.PrintWarning("[FoamCAD] import marker unavailable: %s\n" % _exc)
