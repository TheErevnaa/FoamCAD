# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B092-3: "Follow FoamCAD" reads FoamCAD's own language setting, not the language FoamCAD's text was last
switched to (plain CPython with stubs)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from _module_stubs import patch_modules  # noqa: E402 - Test/ is on the path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import i18n  # noqa: E402


def _app(value):
    group = types.SimpleNamespace(GetString=lambda _key, default="": value if value is not None else default)
    return types.SimpleNamespace(ParamGet=lambda _path: group)


def _qt(system):
    locale = type("QLocale", (), {"language": lambda self: system,
                                  "languageToString": staticmethod(lambda lang: lang)})
    return types.SimpleNamespace(QtCore=types.SimpleNamespace(QLocale=locale))


class _Group(dict):
    def GetString(self, key, default=""):
        return self.get(("s", key), default)

    def SetString(self, key, value):
        self[("s", key)] = value

    def RemString(self, key):
        self.pop(("s", key), None)

    def GetBool(self, key, default=False):
        return self.get(("b", key), default)

    def SetBool(self, key, value):
        self[("b", key)] = value

    def RemBool(self, key):
        self.pop(("b", key), None)


class KeepCoreLanguageTest(unittest.TestCase):
    def test_deutsch_then_follow_gives_the_kept_language_back(self):
        groups = {i18n.PREF: _Group(), i18n.GENERAL: _Group()}
        app = types.SimpleNamespace(ParamGet=lambda path: groups[path])
        general, own = groups[i18n.GENERAL], groups[i18n.PREF]
        with patch_modules({"FoamApp": app, "PySide6": _qt("English")}):
            general.SetString("Language", "English")
            i18n._keep_core_language()              # Deutsch chosen
            general.SetString("Language", "German")  # the General page saves the switched language
            i18n._keep_core_language()              # a later start with Deutsch keeps the first one
            self.assertEqual(own.GetString(i18n.CORE_KEY), "English")
            i18n._restore_core_language()           # Follow FoamCAD
            self.assertEqual(i18n.foamcad_language(), "English")
            self.assertFalse(own.GetBool(i18n.CORE_SAVED_KEY))

    def test_an_unset_language_is_unset_again(self):
        groups = {i18n.PREF: _Group(), i18n.GENERAL: _Group()}
        app = types.SimpleNamespace(ParamGet=lambda path: groups[path])
        with patch_modules({"FoamApp": app, "PySide6": _qt("English")}):
            i18n._keep_core_language()
            groups[i18n.GENERAL].SetString("Language", "German")
            i18n._restore_core_language()
            self.assertEqual(i18n.foamcad_language(), "English")  # the system's language


class FollowLanguageTest(unittest.TestCase):
    def ask(self, setting, system="English", locale="German"):
        gui = types.SimpleNamespace(getLocale=lambda: locale)  # what the stock switch to Deutsch left behind
        with patch_modules({"FoamApp": _app(setting), "FoamGui": gui, "PySide6": _qt(system)}):
            return i18n.foamcad_language()

    def test_the_general_language_setting_wins(self):
        self.assertEqual(self.ask("French"), "French")

    def test_no_setting_is_the_system_language_not_the_switched_one(self):
        self.assertEqual(self.ask(None), "English")
        self.assertEqual(i18n.FOAMCAD_LOCALES[self.ask(None)], "")

    def test_without_the_app_it_is_english(self):
        with patch_modules({"FoamApp": None}):
            self.assertEqual(i18n.foamcad_language(), "English")


if __name__ == "__main__":
    unittest.main()
