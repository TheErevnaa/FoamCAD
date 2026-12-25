# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-024 W4-F, BUG-3136, a card closes with its document.

Two documents, each with an assembly; a Mate card is open on the first and a Pattern card on the second (a second Mate
card replaces the first since M7 D-B054-1: one card per tool, checked here too). Closing the first document closes its card at
once (it stayed on screen, stale, until Enter found it); the second document's card stays open and usable.
"""
from job_wait import resolve as _settled  # noqa: E402
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import shiboken6
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import assembly_card_host, commands_assembly_mates

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""), flush=True)

    app = QtWidgets.QApplication.instance()

    def pump(ms=200):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

    def shown(card):
        # the panels of the right area are tabs (PLAN-038 F-13-1): one behind another is open, though not on top
        return card is not None and shiboken6.isValid(card) and not card.isHidden()

    docs, cards = [], []
    try:
        for name in ("StaleCardA", "StaleCardB"):
            doc = FoamApp.newDocument(name)
            docs.append(doc.Name)
            FoamApp.setActiveDocument(doc.Name)
            result = _settled(invoke("CAD.ASSEMBLY.CREATE", name="Asm"))
            if result is None or not result.succeeded:
                raise RuntimeError("CAD.ASSEMBLY.CREATE: " + getattr(result, "message", "no result"))
            opened = commands_assembly_mates.pattern_card if cards else commands_assembly_mates.mate_card
            cards.append(opened(doc.getObject("Asm"), (), lambda params: None))
            pump()
        # F-12-16: a card belongs to its document; bringing another one to the front closes it, as Cancel does
        check("the second document's card is open, the first's closed when its document went behind",
              [shown(c) for c in cards] == [False, True],
              str([shown(c) for c in cards]))
        check("each card belongs to its document", [getattr(c, "_foamcad_doc", "") for c in cards] == docs,
              str([getattr(c, "_foamcad_doc", "") for c in cards]))
        FoamApp.closeDocument(docs[0])
        pump(300)
        check("BUG-3136: the card of the closed document closed with it", not shown(cards[0]))
        check("the other document's card stays open", shown(cards[1]))
        check("the open card is the other document's", assembly_card_host.open_card() is cards[1]
              if FoamApp.ActiveDocument is not None and FoamApp.ActiveDocument.Name == docs[1] else True)
        for _n in range(2):
            cards.append(commands_assembly_mates.mate_card(FoamApp.getDocument(docs[1]).getObject("Asm"), (),
                                                           lambda params: None))
            pump()
        check("a second Mate card replaces the first", [shown(c) for c in cards[-2:]] == [False, True])
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for card in cards:
            if card is not None and shiboken6.isValid(card):
                card.reject()
        for name in docs:
            if FoamApp.listDocuments().get(name) is not None:
                FoamApp.closeDocument(name)
    print("BUG-3136 STALE CARD GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug3136_stale_card_gui_check"):
    sys.exit(main())
