# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: M4P-A diagnostic session = saveCopy profile then the light-preview A/B.

One session so the GUI.lock queue is waited once. See m4pa_savecopy_profile_gui_check and m4pa_preview_ab_gui_check.
"""
import sys
from pathlib import Path


def main():
    module = Path(__file__).resolve().parents[1]
    for path in (str(module), str(module / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import importlib.util

    def load(name):
        spec = importlib.util.spec_from_file_location(name + "_lib", str(module / "Test" / (name + ".py")))
        loaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(loaded)  # the files run main() on import under their own names
        return loaded

    prof = load("m4pa_savecopy_profile_gui_check")
    ab = load("m4pa_preview_ab_gui_check")

    return int(prof.main() != 0) + int(ab.main() != 0)


if __name__ in ("__main__", "m4pa_session_gui_check"):
    sys.exit(main())
