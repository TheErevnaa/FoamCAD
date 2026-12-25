# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-10): record and play Facade operations (Advanced > Developer).

Recording keeps the committed Facade calls made through `commands.invoke`;
playing runs a saved file back through the same entry point. Neither edits the
model itself, so there is no operation id of their own.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from .statusbar import user_error, user_message
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from statusbar import user_error, user_message  # type: ignore[no-redef]
try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def _dialog_text(save, caption):  # pragma: no cover - replaced by GUI checks
    try:
        from .options_host import file_dialog
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import file_dialog  # type: ignore[no-redef]

    flt = "FoamCAD macro (*.foamcadmacro.json)"
    return file_dialog("save" if save else "open", FoamGui.getMainWindow(), caption, flt, key="macro",
                       any_document=save)  # BUG-5047: the recording is kept when its document closes


def macro_path(path):
    """D-B089-3: the file a typed save name lands in. The save window may already have added the first part of the
    filter's ending (PullTen -> PullTen.foamcadmacro); only the rest is added. Pure."""
    if path.lower().endswith(".json"):
        return path
    if path.lower().endswith(".foamcadmacro"):
        return path + ".json"  # i18n-ok: a file name, not display text
    return path + ".foamcadmacro.json"


class MacroRecord(_FoamCADCommand):
    menu_text = "Record Operations"
    tool_tip = ("Start recording the model operations you run; click again to stop and save them as a "
                "macro that Play Operations can run on any document with the same object names")
    icon_key = "facaderec"
    operation_id = ""

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self, path=None):  # noqa: N802 - FoamCAD API
        from foamcad.agent import macro

        rec = macro.recorder()
        if not rec.recording:
            rec.start()
            user_message(tr("[FoamCAD] recording operations; run Record Operations again to stop\n"))
            return
        steps = rec.stop()
        if not steps:
            user_message(tr("[FoamCAD] macro stopped: no model operation was run, nothing to save\n"))
            return
        label = getattr(FoamApp.ActiveDocument, "Label", "")
        path = path or _dialog_text(True, tr("Save operation macro"))
        if not path:
            user_message(tr("[FoamCAD] macro discarded: no file chosen (%d steps)\n") % len(steps))
            return
        path = macro_path(path)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(macro.dump(steps, label))
        user_message(tr("[FoamCAD] macro saved: %d steps -> %s\n") % (len(steps), path))


class MacroPlay(_FoamCADCommand):
    menu_text = "Play Operations"
    tool_tip = "Run a saved operation macro through the same governed entry point; stops at the first refusal"
    icon_key = "facadeplay"
    operation_id = ""

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self, path=None):  # noqa: N802 - FoamCAD API
        from foamcad.agent import macro

        from .commands import invoke

        path = path or _dialog_text(False, tr("Play operation macro"))
        if not path:
            return None
        try:
            with open(path, encoding="utf-8") as handle:
                steps = macro.load(handle.read())
        except (OSError, ValueError) as exc:
            user_error(tr("[FoamCAD] Play Operations: %s\n") % kernel_words(exc))
            return None
        with macro.recorder().paused():
            report = macro.replay(steps, invoke)
        if report.ok or "the operation did not run" in report.message:
            (user_message if report.ok else user_error)("[FoamCAD] %s\n" % kernel_words(report.message))
        else:  # D-B089-7: the operation's own notice already says why; the Report view says where the macro stopped
            FoamApp.Console.PrintError("[FoamCAD] %s\n" % report.message)
        return report


def run_step(text):
    """Run one Facade call that the stock macro recorder kept (D-B089-1), at once and like a replayed step."""
    from foamcad.agent import macro

    from .commands import invoke

    op, params = macro.step(text)
    with macro.recorder().paused():
        result = invoke(op, **params)
    if result is None or not (getattr(result, "succeeded", False) or getattr(result, "needs_review", False)):
        raise RuntimeError("%s did not run: %s" % (op, getattr(result, "message", "") or "no result"))  # i18n-ok: a macro error raised into the Python console
    return result


COMMANDS = {
    "FoamCAD_MacroRecord": MacroRecord,
    "FoamCAD_MacroPlay": MacroPlay,
}
