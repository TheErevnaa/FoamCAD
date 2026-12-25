# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4529: the cases of bug4529_print_view_close_gui_check.py on a spreadsheet and on a TechDraw page.

A session of its own, because all five kinds of view in one took over 1800 s. Same variables, same way to run it.
"""
# gui_evidence long session: 1800 s -- 42 cases with real print dialogs, 8 to 17 s each
import runpy
from pathlib import Path

if __name__ in ("__main__", "bug4529_print_view_close_pages_gui_check"):
    # under another name the other check does not start its own cases
    runpy.run_path(str(Path(__file__).with_name("bug4529_print_view_close_gui_check.py")),
                   run_name="bug4529_cases")["main"]("sheet,techdraw")
