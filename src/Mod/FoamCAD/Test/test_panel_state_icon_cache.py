# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2645: a preview-state icon is resolved once per (style, state) and its pixmap once per (style, state, size).

Under the window's style sheet each QStyle.standardIcon() and QIcon.pixmap() call resolves the icon again on the GUI
thread, and an open options card shows a state icon on every preview-state change. Held here under plain CPython with
a stand-in Qt (FoamApp / FoamGui stubbed); the live half is Test/bug2623_2635_commit_gui_check.py.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

with _STUBS:
    from Gui import panel  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Icon:
    def __init__(self, name, made):
        self.name, self.made = name, made

    def pixmap(self, w, h):
        self.made.append(("pixmap", self.name, w, h))
        return ("pixmap", self.name, w, h)


class _Style:
    def __init__(self, made):
        self.made = made

    def standardIcon(self, which):  # noqa: N802 - Qt's name
        self.made.append(("icon", which))
        return _Icon(which, self.made)


class StateIconCache(unittest.TestCase):
    def setUp(self):
        self.made = []
        self.style = _Style(self.made)
        qstyle = types.SimpleNamespace(**{info.icon: info.icon for info in panel.panel_contract.PREVIEW_STATES.values()})
        app = types.SimpleNamespace(style=lambda: self.style)
        self.qtgui = types.SimpleNamespace(QApplication=app, QStyle=qstyle)
        patch = mock.patch.object(panel, "_qt", lambda: (None, self.qtgui))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(panel._STATE_ICONS.clear)
        panel._STATE_ICONS.clear()

    def test_each_state_is_resolved_once_per_style(self):
        for _ in range(5):
            for key in panel.panel_contract.PREVIEW_STATES:
                panel.state_pixmap(key, 16)
                panel.state_icon(key)
        states = len(panel.panel_contract.PREVIEW_STATES)
        self.assertEqual(sum(1 for m in self.made if m[0] == "icon"), states)
        self.assertEqual(sum(1 for m in self.made if m[0] == "pixmap"), states)

    def test_the_same_pixmap_object_comes_back(self):
        self.assertIs(panel.state_pixmap("ready", 16), panel.state_pixmap("ready", 16))
        self.assertIsNot(panel.state_pixmap("ready", 16), panel.state_pixmap("ready", 32))

    def test_a_new_style_resolves_again(self):
        panel.state_pixmap("ready", 16)
        self.style = _Style(self.made)
        panel.state_pixmap("ready", 16)
        self.assertEqual(sum(1 for m in self.made if m[0] == "icon"), 2)

    def test_the_options_card_uses_the_cached_pixmap(self):
        source = (Path(panel.__file__).with_name("options_host.py")).read_text(encoding="utf-8")
        self.assertIn("panel.state_pixmap(key, 16)", source)
        self.assertNotIn("panel.state_icon(key).pixmap(", source)


if __name__ == "__main__":
    unittest.main()
