# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3562 (repeated by PLAN-027 audit-8 CP4, CM3, W1c): after Enter committed Offset face (armed, then the face
clicked) the options status read "Preview - model unchanged". A preview still running when the commit started
finished after it; once the commit rebased the form, the model stamp matched again and the preview's text replaced
the commit's report. A commit now retires every preview in flight (the generation check of BUG-3176).
"""
import unittest
from pathlib import Path

_HOST = Path(__file__).resolve().parents[1] / "Gui" / "options_host.py"


def _body(source, start, end):
    return source[source.index(start):source.index(end, source.index(start))]


class CommitDropsPreview(unittest.TestCase):
    def test_commit_retires_previews_in_flight(self):
        source = _HOST.read_text(encoding="utf-8").replace("\r\n", "\n")
        apply = _body(source, "    def apply_values(after=None):", "    def finish_apply(")
        self.assertLess(apply.index("clear_preview()"), apply.index("generation[0] += 1"))
        self.assertLess(apply.index("generation[0] += 1"), apply.index("result = run(apply)"))
        completed = _body(source, "                def preview_completed(outcome):", "                # BUG-316")
        self.assertLess(completed.index("if mine != generation[0]:\n                        return"),
                        completed.index("status.setText("))


if __name__ == "__main__":
    unittest.main()
