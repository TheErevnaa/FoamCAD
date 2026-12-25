# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: what the window says of a plain shell whose wall goes wrong after an edit of the body (BUG-5116).

The notice is in the interface language and says what to do; a shell that CAD.SHELL makes in its other way, because
the first one gave a wrong wall, says nothing of the kind.
Run: Distribution/gui_evidence.py --script Test/bug5116_shell_notice_gui_check.py --json <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402

SAID = {"": "The wall did not come out right on the body as it is now. Undo the change, or delete this shell and shell "
            "the body again.",
        "de": "Die Wand ist am K\u00f6rper, wie er jetzt ist, nicht richtig entstanden. Die \u00c4nderung r\u00fcckg\u00e4ngig "
              "machen oder diese Schale l\u00f6schen und den K\u00f6rper erneut aush\u00f6hlen."}


def scenario(live, lane):
    run = R.Run(live, lane)

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def fixture(width):
        def make(doc):
            a, b = doc.addObject("Part::Box", "A"), doc.addObject("Part::Box", "B")
            a.Length, a.Width, a.Height = 10, 20, 20
            b.Length, b.Width, b.Height = 21, width, 14
            b.Placement.Base = App.Vector(9, 3, 3)
            doc.addObject("Part::MultiFuse", "Body").Shapes = [b, a]
            doc.recompute()
        return make

    def language(code):
        def switch():
            from Gui import i18n
            i18n.set_language(code)
        L.on_gui(switch)

    def notices():
        def read():
            from Gui import notices as module
            return [entry.text for entry in module.NOTICES.entries()]
        return L.on_gui(read)

    def shell():
        top = ask(lambda doc: next(i for i, f in enumerate(doc.Body.Shape.Faces, 1) if f.CenterOfMass.z > 19.99))
        return live.ex("CAD.SHELL", base="Body", faces=[top], thickness=live.mm(1), name="Shell")

    def widen(doc):
        doc.openTransaction("Edit")
        doc.B.Width = 17
        doc.recompute()
        doc.commitTransaction()
        return doc.Shell.State, doc.Shell.getStatusString()

    try:
        for code, text in SAID.items():
            language(code)
            run.fresh("Edited", fixture(14))
            done, reply = shell()
            lane.check(done and ask(lambda doc: doc.Shell.TypeId) == "Part::Thickness", "%r: a plain shell" % code, reply)
            heard = len(notices())
            state = ask(widen)
            new = notices()[:len(notices()) - heard]
            lane.check("Invalid" in state[0], "  the edit gives a wrong wall: marked as failed", state)
            lane.check(any(text in entry for entry in new), "  the notice says it in the interface language", new)
            live.shot("edited" + code)
            run.fresh("Fallback", fixture(17))
            heard = len(notices())
            done, reply = shell()
            new = notices()[:len(notices()) - heard]
            kind = ask(lambda doc: doc.Shell.TypeId)
            lane.check(done and kind != "Part::Thickness", "  shelled the other way: %s" % kind, reply)
            lane.check(not any(text in entry for entry in new), "  and no word of a wrong wall", new)
    finally:
        language("")
        live.esc_to_idle()
        run.close_doc()


L.run(scenario, "bug5116_shell_notice_gui_check", timeout=300)
