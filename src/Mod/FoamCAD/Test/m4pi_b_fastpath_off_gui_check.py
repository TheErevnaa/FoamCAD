# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 M4P-I diagnostic wrapper.

Sets User parameter:BaseApp/Preferences/View "SinglePickFastPath" to false (legacy pick-all), runs
m4p_b_select_profile_gui_check.py unchanged, then restores the parameter.  Splits the fast-path gain from the
selection-root touch fix in the 10k select profile.
"""
import runpy
import sys
from pathlib import Path


def main():
    import FoamApp
    param = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    previous = param.GetBool("SinglePickFastPath", True)
    param.SetBool("SinglePickFastPath", False)
    try:
        runpy.run_path(str(Path(__file__).with_name("m4p_b_select_profile_gui_check.py")),
                       run_name="m4p_b_select_profile_gui_check")
    except SystemExit as exc:
        return exc.code or 0
    finally:
        param.SetBool("SinglePickFastPath", previous)
    return 0


if __name__ in ("__main__", "m4pi_b_fastpath_off_gui_check"):
    sys.exit(main())
