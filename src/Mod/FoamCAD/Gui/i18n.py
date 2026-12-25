# SPDX-License-Identifier: LGPL-2.1-or-later
"""UX-6: FoamCAD's localisation framework.

Strings in the GUI are English source text. ``tr(text)`` asks Qt's translator
chain (``QCoreApplication.translate``) for the same text in the current
language and falls back to the source, so an untranslated string, a missing
catalogue or a headless run all read as before.

Catalogues are Qt Linguist files in ``Resources/translations``:

* ``FoamCAD_<code>.qm`` - compiled by ``lrelease``; loaded with a stock
  ``QTranslator`` when present;
* ``FoamCAD_<code>.ts`` - the editable source; read by ``TsTranslator`` (a
  ``QTranslator`` that answers from the parsed XML) when no ``.qm`` exists, so
  a language works without a Qt build tool on the machine.

``Gui/i18n_extract.py`` regenerates the ``.ts`` files (lupdate-compatible XML)
from the ribbon spec, the preference page and ``tr()`` calls; translators edit
them in Qt Linguist. The preference ``Mod/FoamCAD/Language`` is ``auto`` (follow
FoamCAD's own language), ``""`` (English) or a catalogue code such as ``de``.

No FoamCAD or Qt import at module level: the pure helpers run in plain CPython.
"""

from __future__ import annotations

from pathlib import Path

CONTEXT = "FoamCAD"
PREF = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
PREF_KEY = "Language"
TRANSLATIONS = Path(__file__).resolve().parents[1] / "Resources" / "translations"

#: Native names for the language picker; a catalogue with no entry shows its code.
LANGUAGE_NAMES = {"de": "Deutsch", "fr": "Français", "es": "Español", "it": "Italiano", "pt": "Português",
                  "ja": "日本語", "zh": "中文", "ru": "Русский", "pl": "Polski", "cs": "Čeština"}  # i18n-ok: native names

#: FoamCAD's language names (FoamGui.supportedLocales / getLocale) -> catalogue code.
FOAMCAD_LOCALES = {"English": "", "German": "de", "French": "fr", "Spanish": "es", "Italian": "it",
                   "Portuguese": "pt", "Japanese": "ja", "Chinese Simplified": "zh", "Russian": "ru",
                   "Polish": "pl", "Czech": "cs"}

_STATE = {"code": "", "translator": None}


def tr(text: str, context: str = CONTEXT, disambiguation: str | None = None) -> str:
    """``text`` in the current language, or ``text`` itself."""
    if not _STATE["code"]:
        return text
    try:
        from PySide6 import QtCore
    except ImportError:  # no Qt (a plain-CPython run)
        return text
    out = QtCore.QCoreApplication.translate(context, text, disambiguation)
    return out or text


def inline(text: str) -> str:
    """The word ``text`` in the middle of a sentence: lower case in English, the translation as it stands otherwise
    (a German noun keeps its capital)."""
    return tr(text) if _STATE["code"] else text.lower()


def kernel_words(message) -> str:
    """What the kernel says (*message*: its text or an exception) as the window shows it: the English as it is, in
    another language the translation by ``kernel_texts`` (BUG-5018)."""
    text = "" if message is None else str(message)
    if not _STATE["code"]:
        return text
    try:
        from .result_text import facade_text
    except ImportError:  # the flat module path
        from result_text import facade_text  # type: ignore[no-redef]
    return facade_text(text)


#: BUG-5017: a ribbon label that is written like another one but means something else, by its command: the comment
#: that tells the two apart in the catalogue ("Project" the verb, beside the BIM "Project").
LABEL_MEANINGS = {"FoamCAD_CurveProject": "project a curve onto faces"}


def tr_label(spec) -> str:
    """The label of a ribbon button or menu entry in the current language."""
    return tr(spec.label, disambiguation=LABEL_MEANINGS.get(spec.action))


def message_key(source: str, comment: str | None = None) -> str:
    """How the catalogue's readers and writers name a source with a disambiguation (gettext's way)."""
    return f"{source}\x04{comment}" if comment else source


def trn(singular: str, plural: str, n: int, context: str = CONTEXT) -> str:
    """``singular`` when ``n`` is 1, else ``plural``, in the current language: a counted noun is translated
    as a whole sentence, never as an English "s" suffix (BUG-2459)."""
    return tr(singular if n == 1 else plural, context)


#: Qt dynamic properties holding the English text and tooltip of a widget or action, so a language change can
#: re-label it (BUG-2550). A property, not a Python attribute: it lives as long as the Qt object does.
SOURCE_PROPERTY = "foamcad_source"
TIP_SOURCE_PROPERTY = "foamcad_tip_source"


def keep_source(item, text: str, tip: str | None = None):
    """Record *item*'s English ``text`` (and ``tip``) for ``ribbon.retranslate``; returns *item*."""
    item.setProperty(SOURCE_PROPERTY, text)
    if tip:
        item.setProperty(TIP_SOURCE_PROPERTY, tip)
    return item


def tab_key(tabs, index: int) -> str:
    """The English label of a ribbon tab. Tab text is translated, so code that
    identifies a tab ('Design', 'BIM') must read this and never ``tabText``."""
    data = tabs.tabBar().tabData(index)
    return data if isinstance(data, str) and data else tabs.tabText(index)


def current_language() -> str:
    return _STATE["code"]


def available_languages(directory: Path | None = None) -> list[tuple[str, str]]:
    """``[(code, native name)]`` for every catalogue shipped, English first."""
    folder = Path(directory) if directory is not None else TRANSLATIONS
    codes = set()
    if folder.is_dir():
        for path in folder.glob("FoamCAD_*.*"):
            if path.suffix in (".ts", ".qm"):
                codes.add(path.stem.split("_", 1)[1])
    native = [("", "English")]  # i18n-ok: the language's own name
    return native + [(code, LANGUAGE_NAMES.get(code, code)) for code in sorted(codes)]


def resolve_language(setting: str, foamcad_language: str = "English", directory: Path | None = None) -> str:
    """The catalogue code a preference value means: ``auto`` follows FoamCAD,
    ``""`` is English, a code with no catalogue falls back to English."""
    code = FOAMCAD_LOCALES.get(foamcad_language, "") if setting == "auto" else setting
    return code if code in dict(available_languages(directory)) else ""


def _ts_translator_class():
    from PySide6 import QtCore

    from .i18n_extract import read_ts

    class TsTranslator(QtCore.QTranslator):
        """A QTranslator answering from a Qt Linguist ``.ts`` file."""

        def __init__(self, path, parent=None):
            super().__init__(parent)
            self.catalogue = {key: text for key, text in read_ts(path).items() if text}

        def isEmpty(self):  # noqa: N802 - Qt API
            return not self.catalogue

        def translate(self, context, source, disambiguation=None, n=-1):
            return (self.catalogue.get((context, message_key(source, disambiguation)))
                    or self.catalogue.get((context, source)))

    return TsTranslator


def _load_translator(code: str, directory: Path | None = None):
    from PySide6 import QtCore

    folder = Path(directory) if directory is not None else TRANSLATIONS
    qm = folder / f"FoamCAD_{code}.qm"
    ts = folder / f"FoamCAD_{code}.ts"
    if qm.is_file():
        translator = QtCore.QTranslator()
        if translator.load(str(qm)):
            return translator
    if ts.is_file():
        translator = _ts_translator_class()(str(ts))
        return translator if not translator.isEmpty() else None
    return None


def activate_stock_language(code: str) -> bool:
    """BUG-1012: make the stock catalogues (File menu, quick access toolbar,
    stock command text) follow FoamCAD's language through
    ``FoamGui.activateLanguage``. ``""`` is English. False when the binding or
    the stock catalogue is missing (headless run, language not shipped)."""
    try:
        import FoamGui

        activate = FoamGui.activateLanguage
    except (ImportError, AttributeError):
        return False
    name = next((n for n, c in FOAMCAD_LOCALES.items() if c == code), None)
    if name is None:
        return False
    try:
        return bool(activate(name))
    except Exception:  # noqa: BLE001 - stock translator problems never block FoamCAD text
        return False


def set_language(code: str, directory: Path | None = None) -> bool:
    """Switch the GUI language. ``""`` is English. False (and nothing changes)
    for a code with no catalogue. The ribbon is re-labelled by ``ribbon.retranslate``."""
    from PySide6 import QtCore

    app = QtCore.QCoreApplication.instance()
    if app is None:
        return False
    if code == _STATE["code"]:
        return True
    translator = None
    if code:
        translator = _load_translator(code, directory)
        if translator is None:
            return False
    old = _STATE["translator"]
    if old is not None:
        app.removeTranslator(old)
    _STATE["translator"], _STATE["code"] = translator, code
    if translator is not None:
        app.installTranslator(translator)
    activate_stock_language(code)
    return True


def preference_value() -> str:
    import FoamApp

    return FoamApp.ParamGet(PREF).GetString(PREF_KEY, "auto")


GENERAL = "User parameter:BaseApp/Preferences/General"
#: D-B092-3: FoamCAD's own language setting (Preferences > General > Language) as it was before FoamCAD's text was
#: set to a language of its own. That switch also switches FoamCAD's stock text (BUG-1012), and the General page then
#: shows and saves the switched language, so "Follow FoamCAD" read the switched language back.
CORE_KEY = "CoreLanguage"
CORE_SAVED_KEY = "CoreLanguageSaved"


def foamcad_language() -> str:
    """The language FoamCAD itself is set to: Preferences > General > Language, else the system's language, as
    FoamCAD reads it at start (not ``FoamGui.getLocale()``, which ``activate_stock_language`` changes)."""
    try:
        import FoamApp
        from PySide6 import QtCore

        system = QtCore.QLocale.languageToString(QtCore.QLocale().language())
        return FoamApp.ParamGet(GENERAL).GetString("Language", system) or system
    except Exception:  # noqa: BLE001 - headless or not yet started
        return "English"


def _keep_core_language() -> None:
    """Before FoamCAD's text first takes a language of its own: keep FoamCAD's own language setting (once)."""
    try:
        import FoamApp

        own = FoamApp.ParamGet(PREF)
        if not own.GetBool(CORE_SAVED_KEY, False):
            own.SetString(CORE_KEY, FoamApp.ParamGet(GENERAL).GetString("Language", ""))
            own.SetBool(CORE_SAVED_KEY, True)
    except Exception:  # noqa: BLE001 - headless or not yet started
        pass


def _restore_core_language() -> None:
    """Back to "Follow FoamCAD": FoamCAD's own language setting is the one kept before the switch."""
    try:
        import FoamApp

        own = FoamApp.ParamGet(PREF)
        if own.GetBool(CORE_SAVED_KEY, False):
            kept = own.GetString(CORE_KEY, "")
            general = FoamApp.ParamGet(GENERAL)
            if kept:
                general.SetString("Language", kept)
            else:
                general.RemString("Language")
            own.RemString(CORE_KEY)
            own.RemBool(CORE_SAVED_KEY)
    except Exception:  # noqa: BLE001 - headless or not yet started
        pass


def apply_preference() -> str:
    """Install the language the preference names; returns the code in force."""
    setting = preference_value()
    if setting == "auto":
        _restore_core_language()
    else:
        _keep_core_language()
    code = resolve_language(setting, foamcad_language())
    set_language(code)
    return _STATE["code"]
