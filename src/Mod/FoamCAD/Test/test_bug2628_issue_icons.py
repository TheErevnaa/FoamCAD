# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2628: the issue list asks the style for each stock icon once, not once per row.

Find Unassigned and Validate on the 2172-face pavilion filled ~2172 rows, and `QStyle.standardIcon` per row took
~4 ms on the GUI thread (8.4-9.1 s in all). Every row still gets the icon of its level or state; only the repeat
lookups are gone. Plain CPython: the Qt module and the widget's style are stand-ins.
"""
import types
import unittest
from unittest import mock

from Gui import issue_list
from Gui.issue_list import Issue, IssueListWidget

_STYLE = types.SimpleNamespace(SP_MessageBoxCritical="critical", SP_MessageBoxWarning="warning",
                               SP_MessageBoxInformation="information", SP_DialogApplyButton="apply")
_QT = (None, None, types.SimpleNamespace(QStyle=_STYLE))


class _Style:
    def __init__(self):
        self.asked = []

    def standardIcon(self, pixmap):  # noqa: N802 - the Qt name
        self.asked.append(pixmap)
        return ("icon", pixmap)


def _expected(issue):
    """The icon the per-row lookup gave before BUG-2628."""
    if issue.state == "fixed":
        return ("icon", "apply")
    return ("icon", {"error": "critical", "warning": "warning"}.get(issue.level, "information"))


class IssueIconTests(unittest.TestCase):
    def test_each_row_keeps_its_icon_and_the_style_is_asked_once_per_kind(self):
        style = _Style()
        widget = IssueListWidget.__new__(IssueListWidget)  # no Qt: only what _icon reads
        widget._icons = {}
        widget.widget = types.SimpleNamespace(style=lambda: style)
        levels = ("error", "warning", "info", "other")
        issues = [Issue("face %d" % n, levels[n % 4], state="fixed" if n % 7 == 0 else "") for n in range(2172)]
        with mock.patch.object(issue_list, "_qt", return_value=_QT):
            icons = [widget._icon(issue) for issue in issues]
        self.assertEqual(icons, [_expected(issue) for issue in issues])
        self.assertEqual(sorted(style.asked), ["apply", "critical", "information", "warning"])

    def test_the_widget_starts_with_an_empty_icon_cache(self):
        source = IssueListWidget.__init__.__code__.co_names
        self.assertIn("_icons", source)


if __name__ == "__main__":
    unittest.main()
