# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4780: view_style random_color records an undo step, so a saved document is changed by it and closes only with
a word about the unsaved change; the display-only styles leave the modified flag alone. The real MCP route.

Run: python Distribution/gui_evidence.py --script Test/bug4780_random_color_modified_gui_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp as App  # noqa: E402
import FoamGui as Gui  # noqa: E402
import p24_live as L  # noqa: E402


def scenario(live, lane):
    name = live.c.tool("session_status")[0]["document_id"]
    ok, reply = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Body", length=live.mm(20), width=live.mm(20),
                        height=live.mm(20))
    lane.check(ok, "a body", reply.get("message"))
    path = str(live.folder / "random_color.foamcad")

    def state():
        doc = App.getDocument(name)
        colour = doc.getObject("Body").ViewObject.ShapeAppearance[0].DiffuseColor
        return {"modified": Gui.getDocument(name).Modified, "undo": doc.UndoCount,
                "colour": tuple(round(c, 3) for c in colour)}

    saved, err = live.c.tool("document_save", path=path)
    before = L.on_gui(state)
    lane.check(not err and before["modified"] is False, "saved, not modified", (before, saved))

    for args in ({"style": "wireframe"}, {"translucent": True, "objects": ["Body"]}, {"style": "as_is"}):
        reply, err = live.c.tool("view_style", **args)
        now = L.on_gui(state)
        lane.check(not err and now["modified"] is False and now["undo"] == before["undo"],
                   "view_style %s is display only: not modified, no undo step" % args, (now, reply if err else ""))

    reply, err = live.c.tool("view_style", random_color=True, objects=["Body"])
    after = L.on_gui(state)
    lane.check(not err and after["colour"] != before["colour"] and after["undo"] == before["undo"] + 1,
               "random_color gives a colour and records one undo step", (before, after, reply if err else ""))
    lane.check(after["modified"] is True, "the document is modified after random_color", after)
    reply, err = live.c.tool("document_close")
    lane.check(err and "has unsaved changes" in str(reply.get("message")),
               "document_close without a flag is refused: has unsaved changes", reply)
    if err:
        L.on_gui(lambda: App.getDocument(name).undo())
        undone = L.on_gui(state)
        lane.check(undone["colour"] == before["colour"], "one Undo gives the colour back", undone)
        reply, err = live.c.tool("document_close", discard_unsaved=True)
        lane.check(not err, "document_close with discard_unsaved closes it", reply)


L.run(scenario, "bug4780_random_color_modified_gui_check")
