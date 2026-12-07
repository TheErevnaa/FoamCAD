# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-024 W4-F, BUG-3136, a Mate card closes with its document.

Two documents, each with an assembly; a Mate card is open on each. Closing the first document closes its card at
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
        return card is not None and shiboken6.isValid(card) and card.isVisible()

    docs, cards = [], []
    try:
        for name in ("StaleCardA", "StaleCardB"):
            doc = FoamApp.newDocument(name)
            docs.append(doc.Name)
            FoamApp.setActiveDocument(doc.Name)
            result = _settled(invoke("CAD.ASSEMBLY.CREATE", name="Asm"))
            if result is None or not result.succeeded:
                raise RuntimeError("CAD.ASSEMBLY.CREATE: " + getattr(result, "message", "no result"))
            cards.append(commands_assembly_mates.mate_card(doc.getObject("Asm"), (), lambda params: None))
            pump()
        check("a Mate card is open on each document", all(shown(c) for c in cards))
        check("each card belongs to its document", [getattr(c, "_foamcad_doc", "") for c in cards] == docs,
              str([getattr(c, "_foamcad_doc", "") for c in cards]))
        FoamApp.closeDocument(docs[0])
        pump(300)
        check("BUG-3136: the card of the closed document closed with it", not shown(cards[0]))
        check("the other document's card stays open", shown(cards[1]))
        check("the open card is the other document's", assembly_card_host.open_card() is cards[1]
              if FoamApp.ActiveDocument is not None and FoamApp.ActiveDocument.Name == docs[1] else True)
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
