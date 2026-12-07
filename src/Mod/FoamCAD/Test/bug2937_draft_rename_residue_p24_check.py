# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2937 (High): no ``FoamCAD.`` module prefix in Draft command strings.

Baseline fault (PLAN-023A A-L2b-001, confirmed by A4): Arc by 3 Points raises ``NameError: name 'FoamCAD' is not
defined``: ``gui_arcs.py:602-604`` and ``gui_stretch.py:321,377-482`` build ``"FoamCAD." + str(vector)`` command
strings (PLAN-018 rename residue); the App module is ``FoamApp``.
Acceptance (PLAN-024 wave 1, lane 1-B): no ``FoamCAD.`` name left in Draft code paths (grep check), and a command
string built the way gui_arcs builds it evaluates.

Scans the Draft and BIM modules of the running build (App.getHomePath()/Mod), skipping compiled resources (*_rc.py).
Run: python Distribution/run_checks.py --filter bug2937_draft_rename_residue_p24_check
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import V, check, finish  # noqa: E402
import FoamApp  # noqa: E402

# a string literal that ends in "FoamCAD." (a module prefix glued to generated code), or FoamCAD.<Vector|...>( code
LITERAL = re.compile(r"""["'][^"'\n]*\bFoamCAD\.["']""")
CODE = re.compile(r"""\bFoamCAD\.(Vector|Placement|Rotation|Matrix|ActiveDocument|getDocument|Console|Units)\b""")

mod = Path(FoamApp.getHomePath()) / "Mod"
hits = []
scanned = 0
for sub in ("Draft", "BIM"):
    for path in sorted((mod / sub).rglob("*.py")):
        if path.name.endswith("_rc.py"):
            continue
        scanned += 1
        for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            code = line.split("#", 1)[0] if not LITERAL.search(line) else line
            if LITERAL.search(line) or CODE.search(code):
                hits.append(f"{path.relative_to(mod)}:{n}: {line.strip()[:110]}")
print(f"    scanned {scanned} files under {mod}")
for h in hits[:30]:
    print("    " + h)
check(scanned > 50, "the Draft and BIM sources were found")
check(not hits, f"no FoamCAD. module prefix in Draft/BIM command strings ({len(hits)} found)")

# the arc command as gui_arcs.py builds it (module prefix + str(Vector)), with the prefix the product uses now
src = (mod / "Draft" / "draftguitools" / "gui_arcs.py").read_text(encoding="utf-8", errors="replace")
m = re.search(r'_cmd \+= "([A-Za-z_]+)\." \+ str\(self\.points\[0\]\)', src)
prefix = m.group(1) if m else "FoamApp"
print(f"    gui_arcs.py arc prefix: {prefix!r}")
expr = "[" + ", ".join(prefix + "." + str(V(*p)) for p in ((0, 0, 0), (5, 5, 0), (10, 0, 0))) + "]"
try:
    import __main__  # Gui.doCommand runs its strings in the interpreter's __main__ namespace
    pts = eval(expr, dict(vars(__main__)))
    ok, why = len(pts) == 3, ""
except Exception as exc:  # noqa: BLE001
    ok, why = False, f"{type(exc).__name__}: {exc}"
check(ok, "the Arc by 3 Points point list evaluates " + why)
finish("bug2937_draft_rename_residue_p24_check")
