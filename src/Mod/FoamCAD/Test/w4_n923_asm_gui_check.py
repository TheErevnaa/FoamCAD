# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-23 (assembly half): repeated configured components, a 20-part mechanism, conflict diagnosis, replace
and relocate, driven through the GUI.

Run with ``Distribution/gui_evidence.py --script Test/w4_n923_asm_gui_check.py``. The oracle is declared in
``Plan/artifacts/plan015-W4-20261024/N9-23/ORACLE.md`` before the run. Routes per step: GUI = QTest mouse/key events
on real widgets; SETUP = facade call through Gui.commands.invoke (fixture build, never counted as a GUI pass);
READ = in-session read-back from FoamCAD objects or a facade read operation (the MCP server was unavailable).
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import re
import sys
import tempfile
import traceback
from pathlib import Path


def main():
    import FoamApp
    import Part

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from w4_n923_common import EVIDENCE, Kit, Recorder
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    rec = Recorder("asm")
    g = Kit()
    Q = g.Q
    V = FoamApp.Vector
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
    out_dir = EVIDENCE / "docs"
    out_dir.mkdir(parents=True, exist_ok=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, getattr(result, "message", "no result")))
        return result

    def payload(result, kind, key=None, value=None):
        for artifact in result.artifacts:
            if artifact.kind == kind and (key is None or artifact.payload.get(key) == value):
                return artifact.payload
        return None

    def open_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        g.FoamGui.setActiveDocument(doc.Name)
        g.settle()
        return doc

    def joints(doc):
        return [o for o in doc.Objects if getattr(o, "JointType", None) is not None]

    def links(doc, asm):
        return [o for o in doc.getObject(asm).Group if o.TypeId == "App::Link"]

    def ok_button(dialog):
        return dialog.findChild(g.QtWidgets.QDialogButtonBox).button(g.QtWidgets.QDialogButtonBox.Ok)

    def close_cards():
        for dialog in g.window.findChildren(g.QtWidgets.QDialog):
            if dialog.objectName().startswith("FoamCAD") and dialog.isVisible():
                dialog.reject()
        g.pump(100)

    def close_button(dialog):
        for button in dialog.findChildren(g.QtWidgets.QPushButton):
            if button.text().replace("&", "") == "Close":
                return button
        return None

    def notice():
        from Gui import statusbar
        return statusbar._LAST_NOTICE[0] or ""

    # =================================================================== A1 repeated configured components (Q03)
    def scenario_bolts():
        import math as m
        doc = open_doc("N923Bolts")
        BOLTS = {"M6": (6.0, 20.0, 10.0, 4.0, 0.6, "BLT-M6x20", "Steel 8.8", False),
                 "M8": (8.0, 30.0, 13.0, 5.3, 0.8, "BLT-M8x30", "Brass", True),
                 "M10": (10.0, 40.0, 16.0, 6.4, 1.0, "BLT-M10x40", "Stainless A2", False)}

        def volume(name):
            d, length, hd, hh, c, _pn, _mat, suppress = BOLTS[name]
            r, rh = d / 2.0, hd / 2.0
            v = m.pi * r * r * length + m.pi * rh * rh * hh
            return v - (0.0 if suppress else m.pi * c * c * (r - c / 3.0))

        # Part: PartDesign body driven by parameters (SETUP).
        body = doc.addObject("PartDesign::Body", "Bolt")
        shank = body.newObject("PartDesign::AdditiveCylinder", "Shank")
        shank.Radius, shank.Height = 3.0, 20.0
        head = body.newObject("PartDesign::AdditiveCylinder", "Head")
        head.Radius, head.Height = 5.0, 4.0
        head.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 180))
        doc.recompute()
        edge = next(i for i, e in enumerate(head.Shape.Edges, 1)
                    if e.Curve.__class__.__name__ == "Circle" and abs(e.Curve.Center.z - 20.0) < 1e-6)
        chamfer = body.newObject("PartDesign::Chamfer", "Chamfer")
        chamfer.Base = (head, ["Edge%d" % edge])
        chamfer.Size = 0.6
        doc.recompute()
        d, length, hd, hh, c = BOLTS["M6"][:5]
        for name, value in (("Shank d", d), ("Length", length), ("Head d", hd), ("Head h", hh), ("Chamfer", c)):
            run("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
        for name, formula in (("Shank r", "shank_d / 2"), ("Head r", "head_d / 2")):
            run("PARAM.REGISTER", name=name, formula=formula)
        for pid, obj, prop in (("shank_r", "Shank", "Radius"), ("length", "Shank", "Height"),
                               ("head_r", "Head", "Radius"), ("head_h", "Head", "Height"),
                               ("chamfer", "Chamfer", "Size")):
            run("PARAM.BIND.PROPERTY", parameter=pid, object=obj, property=prop)
        run("PARAM.REGENERATE", values={})
        for name, (d, length, hd, hh, c, pn, mat, suppress) in BOLTS.items():
            params = dict(name=name, values={"shank_d": mm(d), "length": mm(length), "head_d": mm(hd), "head_h": mm(hh),
                                             "chamfer": mm(c)},
                          properties={"part_number": pn, "material": mat, "description": "Hex bolt " + name})
            if suppress:
                params["suppressed"] = ["Chamfer"]
            run("PARAM.CONFIG.ADD", **params)
        rec.step("A1.0 part + 3 configurations", "SETUP facade", "body volume = M6 closed form %.4f" % volume("M6"),
                 abs(body.Shape.Volume - volume("M6")) < 1e-6 * volume("M6"), "%.4f" % body.Shape.Volume)

        asm = run("CAD.ASSEMBLY.CREATE", name="BoltAsm").created[0].identifier
        first = run("CAD.ASSEMBLY.INSERT", assembly=asm, source="Bolt", name="B1",
                    position=[mm(0), mm(0), mm(0)]).created[0].identifier
        rec.step("A1.1 first occurrence", "SETUP facade", "1 link to the Bolt body", len(links(doc, asm)) == 1,
                 str([o.Name for o in links(doc, asm)]))

        # Pattern card: linear count 8 spacing 14 along X, real input.
        g.FoamGui.Selection.clearSelection()
        g.FoamGui.Selection.addSelection(doc.Name, first)
        how = g.press_ribbon("FoamCAD_AssemblyPattern")
        dialog = g.card("FoamCADAssemblyPatternCard")
        rec.step("A1.2 Pattern card opens from the ribbon", "GUI (%s); occurrence picked by API selection" % how,
                 "card visible with the occurrence in Components", dialog is not None,
                 dialog.findChild(g.QtWidgets.QLineEdit, "FoamCADPatternTargets").text() if dialog else "")
        if dialog is not None:
            g.type_into(dialog.findChild(g.QtWidgets.QSpinBox, "FoamCADPatternCount"), "8")
            g.type_into(dialog.findChild(g.QtWidgets.QDoubleSpinBox, "FoamCADPatternSpacing"), "14")
            g.click(ok_button(dialog), 300)
            g.wait(lambda: g.card("FoamCADAssemblyPatternCard") is None, 5.0)
        occ = links(doc, asm)
        rec.step("A1.3 pattern makes 8 occurrences", "GUI typed count/spacing + OK; READ links",
                 "8 App::Link in the assembly", len(occ) == 8, str(len(occ)))
        xs = sorted(round(o.Placement.Base.x, 6) for o in occ)
        rec.step("A1.4 occurrences are 14 mm apart on X", "READ", "x = 0,14,...,98",
                 xs == [14.0 * i for i in range(8)], str(xs))
        vols = [o.Shape.Volume for o in occ]
        want = volume("M6")
        rec.step("A1.5 every occurrence has the M6 closed-form volume", "READ", "%.4f each (rel 1e-6)" % want,
                 all(abs(v - want) < 1e-6 * want for v in vols), str([round(v, 4) for v in vols]))
        # one undo step
        g.ctrl(doc, Q.Key_Z)
        after_undo = len(links(doc, asm))
        g.ctrl(doc, Q.Key_Y)
        after_redo = len(links(doc, asm))
        rec.step("A1.6 pattern is one undo step", "GUI Ctrl+Z / Ctrl+Y on the 3D view",
                 "undo -> 1 link, redo -> 8 links", (after_undo, after_redo) == (1, 8), "%d -> %d" % (after_undo, after_redo))

        # Activate configurations through the Parameters panel and the ribbon Activate button.
        def activate(name):
            g.press_ribbon("FoamCAD_ParametersPanel")
            g.pump(400)
            panel = g.dock("FoamCADParameters")
            listing = getattr(panel, "_foamcad_config_list", None) if panel is not None else None
            if listing is None:
                return "no configuration list in the Parameters panel"
            for row in range(listing.count()):
                item = listing.item(row)
                if item.data(Q.UserRole) == name:
                    g.QtTest.QTest.mouseClick(listing.viewport(), Q.LeftButton, Q.NoModifier,
                                              listing.visualItemRect(item).center())
                    g.pump(150)
                    break
            else:
                return "configuration %s not listed" % name
            if g.press_ribbon("FoamCAD_ParamConfigActivate") is None:
                return "no Activate button"
            g.pump(600)
            g.settle()
            return ""

        for name in ("M8", "M10"):
            problem = activate(name)
            occ = links(doc, asm)
            vols = [o.Shape.Volume for o in occ]
            want = volume(name)
            rec.step("A1.7 %s: all 8 occurrences follow" % name,
                     "GUI (Parameters panel list click + ribbon Activate); READ link volumes",
                     "%.4f each (rel 1e-6)" % want,
                     not problem and len(vols) == 8 and all(abs(v - want) < 1e-6 * want for v in vols),
                     problem or str([round(v, 4) for v in vols][:3]) + "...")
        undo = doc.UndoCount
        window = g.ctrl(doc, Q.Key_Z)  # BUG-2622: sent to an active window, read once the jobs are idle
        vols = [o.Shape.Volume for o in links(doc, asm)]
        want = volume("M8")
        rec.step("A1.8 activation is one undo step", "GUI Ctrl+Z", "back to M8 %.4f on all 8" % want,
                 len(vols) == 8 and all(abs(v - want) < 1e-6 * want for v in vols),
                 "%s window=%s undo %d->%d" % ([round(v, 4) for v in vols][:3], window, undo, doc.UndoCount))
        g.ctrl(doc, Q.Key_Y)

        # BOM dialog.
        how = g.press_ribbon("FoamCAD_AssemblyBom")
        dialog = g.card("FoamCADAssemblyBomDialog")
        rows = []
        if dialog is not None:
            table = dialog.findChild(g.QtWidgets.QTableWidget, "FoamCADBomTable")
            for r in range(table.rowCount()):
                rows.append([table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())])
            status = dialog.findChild(g.QtWidgets.QLabel, "FoamCADBomStatus").text()
        else:
            status = ""
        bolt_rows = [r for r in rows if r[1].strip() == "Bolt"]
        rec.step("A1.9 BOM dialog lists Bolt x 8", "GUI (%s); READ table cells" % how,
                 "one row Bolt, Qty 8, 8 part(s) in total", len(bolt_rows) == 1 and bolt_rows[0][3] == "8"
                 and "8 part(s)" in status, "%s | %s" % (rows, status))
        if dialog is not None and close_button(dialog) is not None:
            g.click(close_button(dialog))
        rec.limit("A1.10 mixed configurations per occurrence (M6 and M10 side by side)", "declared limit L1",
                  "BUG-1614 is built since W4 round 2 (CAD.ASSEMBLY.OCCURRENCE.CONFIGURE); proved in w4_h7_config_gui_check.py",
                  "not exercised in this journey; occurrences here still follow together (A1.7)")
        doc.saveAs(str(out_dir / "n923_bolts.FCStd"))
        FoamApp.closeDocument(doc.Name)

    # =================================================================== A2/A3 mechanism, replace
    def make_bar(doc, name, length, width=2.0):
        obj = doc.addObject("Part::Feature", name)
        box = Part.makeBox(length, width, width, V(0, -width / 2.0, -width / 2.0))
        pins = [Part.makeCylinder(1.5, 4, V(x, 0, -2)) for x in (0, length)]
        obj.Shape = Part.makeCompound([box] + pins)
        return obj

    def dof_report(asm):
        return payload(run("CAD.ASSEMBLY.DOF", assembly=asm), "assembly_operation", "operation", "dof")

    def scenario_mechanism():
        doc = open_doc("N923Mech")
        count = 20
        for i in range(count):
            make_bar(doc, "K%d" % i, 10.0)
        make_bar(doc, "K5b", 10.0, width=3.0)
        block = doc.addObject("Part::Box", "Block")
        block.Length, block.Width, block.Height = 10, 2, 2
        doc.recompute()
        asm = run("CAD.ASSEMBLY.CREATE", name="Chain").created[0].identifier
        for i in range(count):
            run("CAD.ASSEMBLY.INSERT", assembly=asm, source="K%d" % i, name="LK%d" % i,
                position=[mm(10 * i), mm(0), mm(0)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target="LK0")
        rec.step("A2.0 20 occurrences, K0 grounded", "SETUP facade", "20 links", len(links(doc, asm)) == 20,
                 str(len(links(doc, asm))))

        # Three hinges with the Mate card (typed references, type chosen by keyboard, keep position).
        card_ok = []
        for i in (1, 2, 3):
            before = len(joints(doc))
            g.FoamGui.Selection.clearSelection()
            how = g.press_ribbon("FoamCAD_AssemblyMate")
            dialog = g.card("FoamCADAssemblyMateCard")
            if dialog is None:
                card_ok.append((i, "card did not open"))
                continue
            ref1 = dialog.findChild(g.QtWidgets.QLineEdit, "FoamCADMateRef1")
            ref2 = dialog.findChild(g.QtWidgets.QLineEdit, "FoamCADMateRef2")
            g.type_into(ref1, "LK%d.Face10" % (i - 1))
            g.type_into(ref2, "LK%d.Face7" % i)
            label = dialog.findChild(g.QtWidgets.QLabel, "FoamCADMateInferred")
            g.wait(lambda: "Inferred:" in label.text() or "Cannot infer" in label.text(), 4.0)
            inferred = label.text()
            kind = dialog.findChild(g.QtWidgets.QComboBox, "FoamCADMateType")
            took = g.pick_combo(kind, "Hinge")
            keep = dialog.findChild(g.QtWidgets.QCheckBox, "FoamCADMateKeepPosition")
            if not keep.isChecked():
                g.click(keep)
            kind_text = kind.currentText()
            rec.trace("reach: hinge card OK click")
            g.click(ok_button(dialog), 400)
            status = dialog.findChild(g.QtWidgets.QLabel, "FoamCADMateStatus")
            g.wait(lambda: "created" in status.text() or "not created" in status.text(), 4.0)
            dialog.reject()  # PLAN-021 A5-01: the card stays open after Mate; this check closes it
            g.wait(lambda: g.card("FoamCADAssemblyMateCard") is None, 4.0)
            made = [j for j in joints(doc)][before:]
            types = [getattr(j, "JointType", None) for j in made]
            card_ok.append((i, how, inferred[:60], kind_text, took, types,
                            g.card("FoamCADAssemblyMateCard") is not None))
        good = all(len(c) == 7 and c[3] == "Hinge" and c[5] == ["Revolute"] and not c[6] for c in card_ok)
        rec.step("A2.1 three Hinge mates through the Mate card", "GUI real input (typed refs, keyboard type pick, click OK)",
                 "each commit = 1 Revolute joint", good, str(card_ok))
        if g.card("FoamCADAssemblyMateCard") is not None:
            close_cards()
        for i in range(4, count):
            run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, name="H%d" % i, joint_type="Revolute",
                reference1="LK%d.Face10" % (i - 1), reference2="LK%d.Face7" % i, keep_position=True)
        rec.step("A2.2 19 hinges in the assembly", "SETUP facade (16) + GUI (3); READ", "19 joints, all Revolute",
                 len(joints(doc)) == 19 and all(j.JointType == "Revolute" for j in joints(doc)),
                 "%d %s" % (len(joints(doc)), sorted({j.JointType for j in joints(doc)})))

        # Joint diagnostics (ribbon drop-down entry) and the independent DOF count.
        rec.trace("reach: joint diagnostics")
        how = g.press_ribbon("FoamCAD_AssemblyJointQuery", "Joint diagnostics")
        g.pump(600)
        report = dof_report(asm)
        expected = (count - 1) * 6 - (count - 1) * 5
        rec.step("A2.3 DOF of the 20-part chain", "GUI (%s) then READ CAD.ASSEMBLY.DOF" % how,
                 "independent count 19*6-19*5 = %d, under_constrained, no conflicts or redundancies" % expected,
                 report["dof"] == expected and report["classification"] == "under_constrained"
                 and not report["conflicting_joints"] and not report["redundant_joints"],
                 "dof=%s class=%s conflicts=%s redundant=%s" % (report["dof"], report["classification"],
                                                               report["conflicting_joints"], report["redundant_joints"]))
        from Gui import assembly_tree
        rec.step("A2.4 nothing painted as offending after diagnostics", "READ assembly_tree marks", "0 painted rows",
                 len(assembly_tree._MARKED) == 0, str(len(assembly_tree._MARKED)))

        # Solve keeps placements.
        before = {o.Name: tuple(o.Placement.Base) + tuple(o.Placement.Rotation.Q) for o in links(doc, asm)}
        rec.trace("reach: solve chain")
        how = g.press_ribbon("FoamCAD_AssemblySolve")
        g.pump(800)
        after = {o.Name: tuple(o.Placement.Base) + tuple(o.Placement.Rotation.Q) for o in links(doc, asm)}
        drift = max(max(abs(a - b) for a, b in zip(before[n], after[n])) for n in before)
        rec.step("A2.5 Solve leaves the keep-position chain in place", "GUI (%s); READ placements" % how,
                 "max placement change < 1e-6", drift < 1e-6, "drift %.3g; notice %r" % (drift, notice()[:80]))

        # ---- A3 Replace K5 by K5b (same pin faces), then the refusal case.
        old = doc.getObject("LK5").Shape.Volume
        pos5 = tuple(doc.getObject("LK5").Placement.Base)
        pins = 2 * math.pi * 1.5 ** 2 * 4
        rec.step("A3.0 K5 old volume", "READ", "40 + %.4f = %.4f" % (pins, 40 + pins), abs(old - (40 + pins)) < 1e-6,
                 "%.4f" % old)
        g.FoamGui.Selection.clearSelection()
        rec.trace("reach: replace K5")
        how = g.press_ribbon("FoamCAD_AssemblyReplace")
        dialog = g.card("FoamCADAssemblyReplaceCard")
        report_text = ""
        if dialog is not None:
            target = dialog.findChild(g.QtWidgets.QComboBox, "FoamCADReplaceTarget")
            source = dialog.findChild(g.QtWidgets.QComboBox, "FoamCADReplaceSource")
            took_t = g.pick_combo(target, "LK5")
            labels = [source.itemText(i) for i in range(source.count())]
            took_s = g.pick_combo(source, "K5b")
            report = dialog.findChild(g.QtWidgets.QLabel, "FoamCADReplaceReport")
            rec.trace("reach: replace OK click")
            g.click(ok_button(dialog), 600)
            report_text = report.text()
            rec.note("replace card: target=%r source=%r keyboard(%s,%s) of %s" % (
                target.currentText(), source.currentText(), took_t, took_s, labels[:30]))
        new = doc.getObject("LK5").Shape.Volume
        linked = doc.getObject("LK5").LinkedObject.Name
        rec.step("A3.1 Replace card swaps K5 for K5b", "GUI (%s) real input; READ" % how,
                 "linked part K5b, volume %.4f, placement unchanged, report 'Kept 2'" % (90 + pins),
                 dialog is not None and linked == "K5b" and abs(new - (90 + pins)) < 1e-6
                 and tuple(doc.getObject("LK5").Placement.Base) == pos5 and report_text.startswith("Kept 2"),
                 "linked=%s vol=%.4f report=%r" % (linked, new, report_text))
        rec.step("A3.2 joints of K5 still active after replace", "READ", "H5/H6 style joints on LK5 not suppressed",
                 all(not getattr(j, "Suppressed", False) for j in joints(doc)),
                 str([j.Name for j in joints(doc) if getattr(j, "Suppressed", False)]))
        report2 = dof_report(asm)
        rec.step("A3.3 DOF unchanged after replace", "READ CAD.ASSEMBLY.DOF", "19", report2["dof"] == expected,
                 "dof=%s" % report2["dof"])
        close_cards()
        # Refusal: Block has no pin faces; "Refuse the replacement" must leave K7 untouched.
        rec.trace("reach: refuse replace")
        n_joints = len(joints(doc))
        before_vol = doc.getObject("LK7").Shape.Volume
        how = g.press_ribbon("FoamCAD_AssemblyReplace")
        dialog = g.card("FoamCADAssemblyReplaceCard")
        message = ""
        if dialog is not None:
            g.pick_combo(dialog.findChild(g.QtWidgets.QComboBox, "FoamCADReplaceTarget"), "LK7")
            g.pick_combo(dialog.findChild(g.QtWidgets.QComboBox, "FoamCADReplaceSource"), "Block")
            g.pick_combo(dialog.findChild(g.QtWidgets.QComboBox, "FoamCADReplaceUnmapped"), "Refuse")
            report = dialog.findChild(g.QtWidgets.QLabel, "FoamCADReplaceReport")
            g.click(ok_button(dialog), 600)
            g.settle()  # BUG-2606: the routed REPLACE answers on the card when its worker ends
            message = report.text()
        rec.step("A3.4 refused replacement is explained and changes nothing", "GUI (%s); READ" % how,
                 "card says refused, LK7 still K7 (volume %.4f), joint count %d" % (before_vol, n_joints),
                 # BUG-2606: a routed refusal names its reason on the card ("Replace refused: <why>"), as an inline
                 # one did; b8 showed only "Replace did not complete; nothing was changed."
                 dialog is not None and message.startswith("Replace refused: ")
                 and len(message) > len("Replace refused: ") and doc.getObject("LK7").LinkedObject.Name == "K7"
                 and abs(doc.getObject("LK7").Shape.Volume - before_vol) < 1e-9 and len(joints(doc)) == n_joints,
                 message[:200])
        close_cards()
        rec.limit("A3.5 native assembly drag of a jointed component", "declared limit L2",
                  "no real-input driver for native drag", "not exercised")
        doc.saveAs(str(out_dir / "n923_mech.FCStd"))
        FoamApp.closeDocument(doc.Name)

    # =================================================================== A4 conflict, interference, relocate
    def scenario_conflict():
        doc = open_doc("N923Conflict")
        for name, base in (("X", (0, 0, 0)), ("Y", (0, 0, 50)), ("Z", (6, 0, 0))):
            box = doc.addObject("Part::Box", name)
            box.Length, box.Width, box.Height = 10, 10, 10
        doc.recompute()
        asm = run("CAD.ASSEMBLY.CREATE", name="Pair").created[0].identifier
        for name, base in (("X", (0, 0, 0)), ("Y", (0, 0, 50)), ("Z", (6, 0, 0))):
            run("CAD.ASSEMBLY.INSERT", assembly=asm, source=name, name="L" + name, position=[mm(v) for v in base])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target="LX")

        def distance_mate(value):
            g.FoamGui.Selection.clearSelection()
            g.press_ribbon("FoamCAD_AssemblyMate")
            dialog = g.card("FoamCADAssemblyMateCard")
            if dialog is None:
                return None, "card did not open"
            g.type_into(dialog.findChild(g.QtWidgets.QLineEdit, "FoamCADMateRef1"), "LX.Face6")
            g.type_into(dialog.findChild(g.QtWidgets.QLineEdit, "FoamCADMateRef2"), "LY.Face5")
            label = dialog.findChild(g.QtWidgets.QLabel, "FoamCADMateInferred")
            g.wait(lambda: "Inferred:" in label.text() or "Cannot infer" in label.text(), 4.0)
            g.pump(300)
            g.pick_combo(dialog.findChild(g.QtWidgets.QComboBox, "FoamCADMateType"), "Distance")
            g.pump(150)
            g.type_into(dialog.findChild(g.QtWidgets.QDoubleSpinBox, "FoamCADMateDistance"), str(value))
            keep = dialog.findChild(g.QtWidgets.QCheckBox, "FoamCADMateKeepPosition")
            if not keep.isChecked():
                g.click(keep)
            before = len(joints(doc))
            status = dialog.findChild(g.QtWidgets.QLabel, "FoamCADMateStatus")
            g.click(ok_button(dialog), 500)
            g.wait(lambda: g.card("FoamCADAssemblyMateCard") is None or "could not" in status.text().lower(), 4.0)
            text = status.text() if g.card("FoamCADAssemblyMateCard") is not None else ""
            return len(joints(doc)) - before, text

        def refusal(text):  # BUG-2606: the card stays open after a mate and says "Mate N created (...)": not a refusal
            return bool(text) and re.match(r"Mate \d+ created", text) is None

        added, text = distance_mate(40)
        d1 = [j.Name for j in joints(doc)]
        rec.step("A4.1 first Distance mate (40 mm, matches the present gap) is accepted", "GUI Mate card real input",
                 "1 joint added, no refusal", added == 1 and not refusal(text),
                 "added=%s names=%s text=%r" % (added, d1, text))
        close_cards()
        added2, text2 = distance_mate(20)
        names = [j.Name for j in joints(doc)]
        refused_names_first = added2 == 0 and any(n in text2 for n in d1)
        rec.note("second mate: added=%s card text=%r joints=%s" % (added2, text2[:200], names))
        close_cards()
        report = dof_report(asm)
        both = len(names) == 2 and sorted(report["conflicting_joints"]) == sorted(names)
        rec.step("A4.2 conflicting second Distance mate (20 mm) is diagnosed",
                 "GUI Mate card; READ CAD.ASSEMBLY.DOF",
                 "either refused naming the first joint, or accepted and BOTH joints named conflicting (class inconsistent)",
                 refused_names_first or (both and report["classification"] == "inconsistent"),
                 "added=%s class=%s conflicting=%s names=%s text=%r" % (
                     added2, report["classification"], report["conflicting_joints"], names, text2[:160]))
        # Solve from the ribbon: must fail and name the joints (when two exist), positions unchanged.
        before = {o.Name: tuple(o.Placement.Base) for o in links(doc, asm)}
        how = g.press_ribbon("FoamCAD_AssemblySolve")
        g.pump(800)
        after = {o.Name: tuple(o.Placement.Base) for o in links(doc, asm)}
        text = notice()
        from Gui import assembly_tree
        rec.step("A4.3 Solve reports the conflict and moves nothing", "GUI (%s); READ notice + placements" % how,
                 "notice names the conflicting joints (or the card already refused); placements unchanged",
                 before == after and (all(n in text for n in names) if len(names) == 2 else refused_names_first),
                 "notice=%r painted=%d" % (text[:200], len(assembly_tree._MARKED)))

        # Interference card.
        def interference():
            # BUG-2617: the card scopes the check to the selected occurrences. With LZ still selected
            # from Place Component it compared LZ with nothing and reported 0 interferences by default.
            # The rows are about the whole assembly, so nothing is selected and the scope is read back.
            g.FoamGui.Selection.clearSelection()
            g.pump(100)
            g.press_ribbon("FoamCAD_AssemblyInterference")
            dialog = g.card("FoamCADAssemblyInterferenceCard")
            if dialog is None:
                return None, [], ""
            only = dialog.findChild(g.QtWidgets.QCheckBox, "FoamCADInterferenceSelectedOnly")
            if only is None or only.isChecked():
                close_cards()
                return dialog, [], "selection scope still on (%s)" % (only.text() if only is not None else "no box")
            g.click(dialog.findChild(g.QtWidgets.QPushButton, "FoamCADInterferenceCheck"), 500)
            _idle()
            g.wait(lambda: "Press Check" not in dialog.findChild(g.QtWidgets.QLabel, "FoamCADInterferenceSummary").text(), 5.0)
            table = dialog.findChild(g.QtWidgets.QTableWidget, "FoamCADInterferenceTable")
            rows = [[table.item(r, c).text() if table.item(r, c) else "" for c in range(4)] for r in range(table.rowCount())]
            summary = dialog.findChild(g.QtWidgets.QLabel, "FoamCADInterferenceSummary").text()
            close_cards()
            return dialog, rows, summary

        def whole(summary):  # BUG-2617: all three parts and all three pairs were compared
            return re.search(r" in 3 part\(s\)\. Broadphase: \d+ of 3 pair\(s\)", summary) is not None

        _d, rows, summary = interference()
        xz = next((r for r in rows if set(r[0].replace(" ", "").split("/")) == {"LX", "LZ"}), None)
        others = [r for r in rows if r is not xz]
        rec.step("A4.4 Interference card finds X/Z with common volume 400", "GUI Interference card real click on Check; READ table",
                 "X/Z INTERFERES 400.000 mm3; X/Y and Y/Z not interfering",
                 whole(summary) and xz is not None and xz[1] == "INTERFERES" and abs(float(xz[2]) - 400.0) < 1e-3
                 and all(r[1] != "INTERFERES" for r in others),
                 "%s | %s" % (rows, summary))

        # Relocate Z with the Place Component dock.
        g.FoamGui.Selection.clearSelection()
        g.FoamGui.Selection.addSelection(doc.Name, "LZ")
        how = g.press_ribbon("FoamCAD_AssemblyPlace")
        g.pump(500)
        dock = g.dock("FoamCADAssemblyPlace")
        moved = False
        detail = "dock missing"
        if dock is not None:
            g.pump(400)
            sx = dock._foamcad_position["x"]
            g.type_into(sx, "30")
            g.wait(lambda: dock._foamcad_place.isEnabled(), 90.0)  # BUG-2583: the preview lane answers later
            detail = "x spin=%s status=%r done_enabled=%s" % (sx.value(), dock._foamcad_status.text()[:80],
                                                              dock._foamcad_place.isEnabled())
            if dock._foamcad_place.isEnabled():
                g.click(dock._foamcad_place, 500)
            moved = abs(doc.getObject("LZ").Placement.Base.x - 30.0) < 1e-6
        rec.step("A4.5 Place Component moves Z to x=30", "GUI (%s) typed value + Done; occurrence picked by API selection" % how,
                 "LZ placement x = 30 (y,z unchanged)", moved and abs(doc.getObject("LZ").Placement.Base.y) < 1e-9
                 and abs(doc.getObject("LZ").Placement.Base.z) < 1e-9,
                 "%s placement=%s" % (detail, tuple(doc.getObject("LZ").Placement.Base)))
        _d, rows, summary = interference()
        at = tuple(doc.getObject("LZ").Placement.Base)
        rec.step("A4.6 after relocation no pair interferes",
                 "GUI Interference card on the whole assembly (selection cleared, scope box off); READ table",
                 "LZ at x=30; 0 interferences among 3 parts and 3 pairs",
                 abs(at[0] - 30.0) < 1e-6 and whole(summary) and summary.startswith("0 interference(s)")
                 and all(r[1] != "INTERFERES" for r in rows),
                 "LZ=%s %s | %s" % (at, rows, summary))
        doc.saveAs(str(out_dir / "n923_conflict.FCStd"))
        rec.trace("reach: conflict doc saved")
        FoamApp.closeDocument(doc.Name)
        rec.trace("reach: conflict doc closed")

    for scenario in (scenario_bolts, scenario_mechanism, scenario_conflict):
        try:
            scenario()
        except Exception:
            traceback.print_exc()
            rec.step("%s completes without exception" % scenario.__name__, "driver", "no exception", False,
                     traceback.format_exc().splitlines()[-1])
        finally:
            rec.trace("reach: cleanup of %s" % scenario.__name__)
            try:
                close_cards()
                rec.trace("reach: cards closed")
                for name in list(FoamApp.listDocuments()):
                    if name.startswith("N923"):
                        FoamApp.closeDocument(name)
                rec.trace("reach: docs closed")
            except BaseException as exc:
                rec.trace("cleanup raised %s: %s" % (type(exc).__name__, exc))
                rec.note("cleanup raised %s: %s" % (type(exc).__name__, exc))
    rec.dump()
    return 1 if rec.failed else 0


if __name__ in ("__main__", "w4_n923_asm_gui_check"):
    sys.exit(main())
