"""Fix round 5, kernel guards: BUG-344 (CPU-time deadline), BUG-345 (Part.Solid on a shell-less shape),
BUG-346 (an unhealable Fill is a typed refusal with no traceback).  Run under FoamCADCmd.

- BUG-344: the blend failure diagnosis (cad.handlers._blend_diagnosis) stops at a deadline.  The deadline was
  `time.monotonic()` wall time, so a loaded machine cut the diagnosis short although it needed the same CPU time;
  it is now `thicken_robust.Deadline` (CPU-time budget, wall cap 10x).  An injected slow wall clock must not stop
  it; an injected runaway wall clock and burnt CPU time still must.
- BUG-345: `Part.Solid(x)` with no shell in x raises a raw C++ exception that corrupts the interpreter.  Every
  call site goes through `foamcad.cad.safe_solid.solid_from_shell` (or takes `.Shells[i]` directly), so a shell-less
  compound is a catchable refusal.  Test/test_safe_solid.py scans the sources for a call that does neither.
- BUG-346: DIRECT.FILL.HOLE / FILL.FACE_SET on a gap that cannot be healed: typed error_code, precise message,
  no object left behind, and no Python traceback in the console.
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.cad import register_all as register_cad  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.direct import register_all as register_direct  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    V = FoamApp.Vector


def two_discs():
    """Two faces that share no edge: sewing them gives a Compound with no shell."""
    return [Part.Face(Part.Wire(Part.makeCircle(5))), Part.Face(Part.Wire(Part.makeCircle(5, V(0, 0, 20))))]


class _fd_capture:
    """Capture what the process writes to stdout/stderr (FoamCAD's console goes through the C streams)."""

    def __enter__(self):
        self.file = tempfile.TemporaryFile(mode="w+b")
        sys.stdout.flush()
        sys.stderr.flush()
        self.saved = [os.dup(1), os.dup(2)]
        os.dup2(self.file.fileno(), 1)
        os.dup2(self.file.fileno(), 2)
        return self

    def __exit__(self, *exc):
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(self.saved[0], 1)
        os.dup2(self.saved[1], 2)
        for fd in self.saved:
            os.close(fd)
        self.file.seek(0)
        self.text = self.file.read().decode("utf-8", "replace")
        self.file.close()


class _patched:
    """`with _patched(module, name, replacement):` for the length of the block."""

    def __init__(self, module, name, replacement):
        self.module, self.name, self.replacement = module, name, replacement

    def __enter__(self):
        self.saved = getattr(self.module, self.name)
        setattr(self.module, self.name, self.replacement)

    def __exit__(self, *exc):
        setattr(self.module, self.name, self.saved)


@unittest.skipIf(FoamApp is None, native_reason())
class WallClockGuardTests(unittest.TestCase):
    """BUG-344."""

    def diagnosis(self, *patches):
        from foamcad.cad import handlers
        box = Part.makeBox(10, 10, 10)
        with _patched(handlers, "_blend_works", lambda *a, **k: True):   # every probe blends: it runs to its end
            for p in patches:
                p.__enter__()
            try:
                return handlers._blend_diagnosis(box, "Part::Fillet", [1, 2, 3, 4], 1.0, 1.0, "radius")
            finally:
                for p in reversed(patches):
                    p.__exit__()

    def test_a_slow_wall_clock_does_not_cut_the_diagnosis_short(self):
        """`time.monotonic` jumps 100 s per read (a saturated machine): the CPU time used is unchanged."""
        real, t = time.monotonic, [0.0]

        def jumping():
            t[0] += 100.0
            return real() + t[0]
        text = self.diagnosis(_patched(time, "monotonic", jumping))
        self.assertNotIn("stopped at its time limit", text)
        self.assertIn("blends at radius", text)             # it ran on to the size ladder

    def test_a_runaway_wall_clock_still_ends_it(self):
        """The wall cap: a hung call still ends (wall time far past the CPU budget)."""
        real, t = time.perf_counter, [0.0]

        def runaway():
            t[0] += 1.0e6
            return real() + t[0]
        text = self.diagnosis(_patched(time, "perf_counter", runaway))
        self.assertIn("stopped at its time limit", text)

    def test_cpu_time_past_the_budget_ends_it(self):
        from foamcad.cad import thicken_robust as R
        t = [0.0]

        def burn():
            t[0] += 100.0
            return t[0]
        text = self.diagnosis(_patched(R, "clock", burn))
        self.assertIn("stopped at its time limit", text)


@unittest.skipIf(FoamApp is None, native_reason())
class NoShellTests(unittest.TestCase):
    """BUG-345: a shell-less shape is a typed refusal, not a corrupted interpreter."""

    def sewn(self):
        shell = Part.Shell(two_discs())
        shell.sewShape()
        self.assertFalse(shell.Shells)                      # the premise: sewing left no shell
        return shell

    def test_the_helper_refuses_shapes_with_no_shell(self):
        from foamcad.cad.safe_solid import NoShellError, solid_from_shell
        for shape in (self.sewn(), Part.Compound([]), Part.Compound(two_discs()), two_discs()[0], Part.Shape()):
            with self.assertRaises(NoShellError):
                solid_from_shell(shape)

    def test_the_helper_makes_a_solid_from_a_closed_shell(self):
        from foamcad.cad.safe_solid import solid_from_shell
        box = Part.makeBox(1, 2, 3)
        solid = solid_from_shell(box.Shells[0])
        self.assertTrue(solid.isValid())
        self.assertAlmostEqual(abs(solid.Volume), 6.0, places=6)

    def test_sew_heal_gives_none_for_disjoint_faces(self):
        from foamcad.direct import stack
        cyl = Part.makeCylinder(5, 20)
        side = [f for f in cyl.Faces if type(f.Surface).__name__ == "Cylinder"][0]
        keep = [f for f in cyl.Faces if not f.isSame(side)]
        self.assertIsNone(stack._sew_heal(cyl, keep))

    def test_replace_face_refuses_when_the_sewn_faces_share_no_edge(self):
        """direct/nurbs.replace_face: the kept faces are the two end discs and the replacement joins neither."""
        from foamcad.cad.handlers import GeometryError
        from foamcad.direct import nurbs
        cyl = Part.makeCylinder(5, 20)
        index = [i for i, f in enumerate(cyl.Faces, 1) if type(f.Surface).__name__ == "Cylinder"][0]
        far = Part.Face(Part.Wire(Part.makeCircle(5, V(0, 0, 90))))
        with self.assertRaises(GeometryError):
            nurbs.replace_face(cyl, index, far)

    def test_canonical_keeps_a_solid_that_holds_no_shell(self):
        """cad/closed_shell.canonical on a Solid with no shell (its rebuild has nothing to sew) returns it unchanged."""
        from foamcad.cad import closed_shell
        bare = type("Bare", (), {"Shells": [], "CenterOfMass": V(0, 0, 0), "Area": 0.0})()
        stripped = type("Stripped", (), {"ShapeType": "Solid", "Solids": [bare]})()
        self.assertIs(closed_shell.canonical(stripped), stripped)


@unittest.skipIf(FoamApp is None, native_reason())
class UnhealableFillTests(unittest.TestCase):
    """BUG-346."""

    def session(self):
        doc = FoamApp.newDocument("KernelGuards" + uuid4().hex[:6])
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_cad(facade)
        register_direct(facade)
        return doc, graph, facade

    def run_fill(self, command_id, **params):
        doc, graph, facade = self.session()
        try:
            cyl = doc.addObject("Part::Cylinder", "Cyl")
            cyl.Radius, cyl.Height = 5, 20
            doc.recompute()
            before = sorted(o.Name for o in doc.Objects)
            with _fd_capture() as out:
                result = facade.execute(Command(command_id, Actor.USER, Source.GUI, graph.head, uuid4().hex,
                                                dict(base="Cyl", faces=[1], **params)))
            doc.recompute()
            return result, out.text, before, sorted(o.Name for o in doc.Objects), [
                o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State]
        finally:
            FoamApp.closeDocument(doc.Name)

    def check(self, command_id):
        result, console, before, after, broken = self.run_fill(command_id)
        self.assertFalse(result.succeeded)
        self.assertIn("Face1", result.message or "")
        self.assertTrue(getattr(result, "error_code", ""), f"error_code is empty: {result.message}")
        self.assertNotIn("Traceback", console)
        self.assertNotIn("DirectEditError", console)
        self.assertEqual(before, after)
        self.assertEqual(broken, [])

    def test_fill_hole_on_an_unhealable_gap_is_typed_and_silent(self):
        self.check("DIRECT.FILL.HOLE")

    def test_fill_face_set_on_an_unhealable_gap_is_typed_and_silent(self):
        self.check("DIRECT.FILL.FACE_SET")


if __name__ == "__main__":
    unittest.main()
