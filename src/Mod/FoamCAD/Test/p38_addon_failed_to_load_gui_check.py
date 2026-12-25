# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-19-12: an add-on whose InitGui.py fails is shown as failed in Preferences > Add-ons, not as loading next time.

    python Distribution/gui_evidence.py --script Test/p38_addon_failed_to_load_gui_check.py

A window starts with two add-ons in its own profile: the sample, and one whose InitGui.py raises. Controls: the sample
has no status; an add-on put there while the window runs does load at the next start.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_windows  # noqa: E402
from foamcad import addons  # noqa: E402

LOOK = """
import FoamApp, os
from Gui import addons_page
out['profile'] = FoamApp.getUserAppDataDir()
page = addons_page.AddonsPage()
page.refresh()
out['status'] = {state.extension_id: addons_page.status_text(state) for state in page.states}
"""
SAMPLE = Path(__file__).resolve().parent / "fixtures" / "sample_addon"


def broken(mod, name):
    """An add-on with a correct manifest whose InitGui.py raises."""
    folder = mod / name
    folder.mkdir(parents=True)
    (folder / "InitGui.py").write_text("raise RuntimeError('this add-on cannot start')\n", encoding="utf-8")
    (folder / addons.MANIFEST_NAME).write_text(json.dumps({
        "format": "foamcad.addon", "format_version": 1, "id": name, "version": "1.0", "publisher": "Test",
        "entry_points": ["InitGui.py"], "tabs": [{"id": "t", "label": name}],
        "files": {"InitGui.py": addons.digest_file(folder / "InitGui.py")}}), encoding="utf-8")


with p38_windows.Windows("P38 ADD-ON FAILED TO LOAD", 400) as w:
    package = w.work / "sample.zip"
    addons.pack(SAMPLE, package)
    # the first window only shows where the profile of these windows is
    a = w.start("a")
    profile = Path(w.ask(a, LOOK).get("profile", ""))
    if w.check(w.work in profile.parents, "fixture: the windows have a profile of their own"):
        a.close()
        mod = profile / "Mod"
        addons.install(str(package), mod)
        broken(mod, "failing")
        b = w.start("b")
        status = w.ask(b, LOOK).get("status", {})
        w.check(status.get("sample.blocks") == "", "control: the sample add-on is loaded (%s)" % status)
        w.check("failing" in status and "next start" not in status["failing"] and status["failing"],
                "the add-on that failed is shown as failed (%r)" % status.get("failing"))
        broken(mod, "later")
        status = w.ask(b, LOOK).get("status", {})
        w.check(status.get("later") == "Loads at the next start",
                "control: an add-on put there since loads at the next start (%r)" % status.get("later"))
