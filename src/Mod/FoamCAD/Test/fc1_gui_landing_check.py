# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC1 exit criterion 2, the half a console run cannot reach.

    2. FoamCAD starts directly in its curated workspace.

`fc1_distribution_check.py` verifies the *declaration* — branding.xml carries
`StartWorkbench=FoamCADModel`, and FoamCAD reads it. That is necessary and not
sufficient: a workbench that fails to register, or throws while building its
toolbar, would leave the application landing somewhere else with the
declaration still perfectly correct.

So this drives a real GUI session: it starts FoamGui, lets the workbench
list populate, and asks what actually happened. It needs a display, so it is a
separate script rather than part of the console check — and it says so rather
than being silently skipped.

Run:  FoamCAD --run-test <this file>
  or: pixi run FoamCAD -c "exec(open(r'.../fc1_gui_landing_check.py').read())"
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def main() -> int:
    print("=" * 72)
    print("FoamCAD FC1 GUI landing check (exit criterion 2)")
    print("=" * 72)

    try:
        import FoamGui
    except ImportError as exc:
        print(f"{FAIL} FoamGui is unavailable: {exc}")
        return 1

    # ------------------------------------------------------- Qt loads
    print("\n[1] The bundled Qt binding loads")

    try:
        from PySide6 import QtCore
    except Exception as exc:  # noqa: BLE001
        print(f"{FAIL} PySide6 failed: {exc}")
        print(f"{INFO} if a foreign PySide6 shadows the bundled one, Init.py")
        print(f"{INFO}   should have reordered sys.path and warned. Check the log.")
        return 1

    check(True, f"PySide6 loaded against Qt {QtCore.qVersion()}")

    import PySide6

    loaded = Path(PySide6.__file__).resolve()
    check(
        "site-packages" in str(loaded),
        f"PySide6 resolved from {loaded.parent.parent.name}",
    )

    # ------------------------------------------ the workbenches exist
    print("\n[2] The curated workspaces registered (19.1)")

    workbenches = FoamGui.listWorkbenches()
    curated = [w for w in workbenches if w.startswith("FoamCAD")]
    check(len(curated) == 6, f"{len(curated)} FoamCAD workspaces registered: {sorted(curated)}")
    check("FoamCADModel" in workbenches, "FoamCADModel is registered")

    # -------------------------------- the declared start workbench
    print("\n[3] The declared start workbench is the one that exists")

    declared = FoamApp.ParamGet(
        "User parameter:BaseApp/Preferences/General"
    ).GetString("AutoloadModule", "")
    print(f"{INFO} AutoloadModule = {declared or '<unset>'}")

    # AutoloadModule is reported, not asserted, and that is deliberate. It is a
    # *persisted user preference*: `StartupPostProcess::activateWorkbench` reads
    # it with branding's StartWorkbench as the default, and honours whatever it
    # finds as long as that workbench exists. A profile that has been used
    # before -- or one carried over from a pre-branding build -- can legitimately
    # name a native workbench, and overriding a user's chosen startup workspace
    # would be a defect, not a fix. Do not turn this INFO into a check.
    #
    # What *is* a product property is the fallback path, and it is the one that
    # broke: FoamCAD substitutes Config["StartWorkbench"] whenever the
    # preference is unset or names something that does not exist -- which is
    # every fresh install. If that value is not itself a registered workbench,
    # the substitution fails too and the application lands in no workspace at
    # all. That is exactly what `StartWorkbench=FoamCADModel` did while the
    # classes in InitGui.py were named `FoamCADModelWorkbench`.
    configured = FoamApp.ConfigGet("StartWorkbench")
    print(f"{INFO} branding StartWorkbench = {configured or '<unset>'}")
    check(
        bool(configured) and configured in workbenches,
        f"branding's start workbench ({configured!r}) is registered, so a fresh "
        f"profile lands in it (FC1 exit criterion 2)",
    )

    # branding.xml's StartWorkbench feeds FoamCAD's start-workbench logic. The
    # decisive question is not what the preference says but whether the
    # workbench it names can actually be activated.
    check(
        "FoamCADModel" in workbenches,
        "the workbench named by branding.xml exists and can be activated",
    )

    # ------------------------------------------- activate it for real
    print("\n[4] Activating the Model workspace")

    try:
        FoamGui.activateWorkbench("FoamCADModel")
        active = FoamGui.activeWorkbench()
        # The class name *is* the registered name: Gui::ApplicationPy keys the
        # workbench dictionary on `__name__` verbatim. Asserting the two are
        # equal is therefore not a tautology -- it catches a workbench that
        # registered under one name and activated something else.
        check(
            active.__class__.__name__ == "FoamCADModel",
            f"the active workbench is {active.__class__.__name__}",
        )
    except Exception as exc:  # noqa: BLE001
        check(False, f"activating FoamCADModel raised: {exc}")
        return report()

    # A workbench that registers but throws while building its toolbar would
    # land the user in an empty workspace with no error they can act on.
    print("\n[5] Its toolbar built")

    try:
        from Gui.commands import MODEL_TOOLBAR

        registered = FoamGui.listCommands()
        missing = [c for c in MODEL_TOOLBAR if c not in registered]
        check(not missing, f"every toolbar command is registered {missing}")
    except Exception as exc:  # noqa: BLE001
        check(False, f"the toolbar could not be inspected: {exc}")

    # --------------------------------- native access in Advanced mode
    print("\n[6] Native workbenches remain reachable (exit criterion 3)")

    for name in ("PartWorkbench", "SketcherWorkbench", "DraftWorkbench"):
        check(name in workbenches, f"{name} is registered and reachable (3.3)")

    _branding_artwork()

    return report()


def _render(source: str, size: int):
    """An icon rasterised at a fixed size, so two sources are comparable.

    Loading an SVG straight into a QPixmap yields its intrinsic size, and the
    FoamCAD mark (256px) and FoamCAD's (48px) differ there anyway -- comparing
    at a fixed size is what makes the comparison about the drawing.
    """
    from PySide6 import QtGui

    return QtGui.QIcon(source).pixmap(size, size).toImage()


def _staged(config_key: str, fallback_tail: str) -> Path:
    """A declared branding asset, resolved against the running home path.

    Branding paths in branding.xml are relative to the home path -- the
    directory above bin/ -- which for an installed build is the install root
    and for a build tree is build/<config>. That is the copy Qt actually
    loaded, so it is the copy every assertion here has to be about. The
    fallback covers running the check straight out of a source tree, where the
    asset exists without the Mod/FoamCAD/ prefix.
    """
    declared = FoamApp.ConfigGet(config_key)
    if declared:
        candidate = Path(FoamApp.getHomePath()) / declared
        if candidate.exists():
            return candidate
        fallback_tail = declared.split("Mod/FoamCAD/", 1)[-1]
    return _HERE / fallback_tail


def _branding_artwork() -> None:
    """That the declared artwork actually reaches the screen (WP-A3).

    fc1_distribution_check verifies the files exist and agree. It cannot
    verify the mechanism, which is a Qt runtime property: BitmapFactory
    registers the ProgramIcons directory ahead of the compiled-in ":/icons/",
    and QDir resolves search paths in list order, so a freecad.svg in that
    directory shadows FoamCAD's own. AppIcon is hardcoded to "foamcad"
    (Main/MainGui.cpp:198) and cannot be rebranded any other way, so if this
    ordering ever changes the window icon, the About dialog and every
    saved-document thumbnail silently revert to FoamCAD's mark.
    """
    from PySide6 import QtCore, QtGui, QtWidgets

    print("")
    print("[7] Branding artwork resolves at runtime (WP-A3)")

    # Anchor on the tree the *running application* loaded, not on this
    # script's location: the driver runs the check from the source tree while
    # the app's home is the staged build, and comparing the two makes the
    # search-path assertion below fail on a correct build.
    mark = _staged("WindowIcon", "Resources/branding/foamcad.svg")
    check(mark.is_file(), f"mark present in the staged tree ({mark})")

    search = QtCore.QDir.searchPaths("icons")
    check(bool(search), "an 'icons' search path is registered")
    if search:
        first = Path(search[0]).resolve()
        check(
            first == mark.parent.resolve(),
            f"ProgramIcons is searched FIRST (head of path is {first})",
        )

    resolved = _render("icons:freecad.svg", 64)
    check(not resolved.isNull(), "'foamcad' resolves through the icons search path")

    stock = _render(":/icons/freecad.svg", 64)
    if not resolved.isNull() and not stock.isNull():
        # The point of the whole mechanism: the name still resolves, but no
        # longer to FoamCAD's drawing.
        check(resolved != stock, "AppIcon no longer draws FoamCAD's mark")
        check(resolved == _render(str(mark), 64), "AppIcon draws the FoamCAD mark")

    window_icon = QtWidgets.QApplication.windowIcon()
    check(not window_icon.isNull(), "WindowIcon was applied to the application")
    if not window_icon.isNull():
        check(
            window_icon.pixmap(64, 64).toImage() == _render(str(mark), 64),
            "the application window icon is the FoamCAD mark",
        )

    # The splash is painted by C++ onto this image at a position branding.xml
    # declares, and anything past the right edge is simply lost. Measure with
    # this machine's fonts, which is the case the generator could not.
    splash_file = _staged("SplashScreen", "Resources/branding/foamcad-splash.png")
    check(splash_file.is_file(), f"splash present ({splash_file.name})")
    if splash_file.is_file():
        splash = QtGui.QImage(str(splash_file))
        check(not splash.isNull(), "splash image loads")
        title = FoamApp.ConfigGet("ExeName") or "FoamCAD"
        version = "{}.{}.{}{}".format(
            FoamApp.ConfigGet("BuildVersionMajor"),
            FoamApp.ConfigGet("BuildVersionMinor"),
            FoamApp.ConfigGet("BuildVersionPoint"),
            FoamApp.ConfigGet("BuildVersionSuffix"),
        )
        position = FoamApp.ConfigGet("SplashInfoPosition")
        if "," in position and not splash.isNull():
            x = int(position.split(",")[0])
            title_font = QtGui.QFont()
            title_font.setPointSizeF(20.0)
            version_font = QtGui.QFont()
            version_font.setPointSizeF(11.0)
            right = (
                x
                + QtGui.QFontMetrics(title_font).horizontalAdvance(title)
                + 235
                + QtGui.QFontMetrics(version_font).horizontalAdvance(version)
            )
            check(
                right <= splash.width(),
                f"splash version text fits: ends at x={right} of {splash.width()}px",
            )


def report() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC1 GUI LANDING CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("FC1 GUI LANDING CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nFC1 exit criterion 2 is met: the curated workspaces register, the")
    print("workbench branding.xml names exists, it activates, and its toolbar")
    print("builds. Criterion 3's Qt-binding half is met here too — Draft and")
    print("the other native workbenches are registered and reachable.")
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
