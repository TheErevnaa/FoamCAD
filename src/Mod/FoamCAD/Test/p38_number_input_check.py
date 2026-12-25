# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-12-2 (PLAN-038): a decimal comma in a design table or a points file is read as one, or refused in words.

    FoamCADCmd src/Mod/FoamCAD/Test/p38_number_input_check.py

Never a different number: each case names the only value that may stand. Judged by [PASS]/[FAIL] lines.
"""
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p38_param_drivers_check import FoamApp, Model, Quantity, close, mm  # noqa: E402

_failures = []


def check(ok, label):
    print("  [%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        _failures.append(label)


TABLE = (  # label, table, parameter, value (None: must be refused)
    ("control, point", "name;fac\nA;2.5", "fac", 2.5),
    ("control, point with commas between", "name,fac\nA,2.5", "fac", 2.5),
    ("comma, semicolon table", "name;fac\nA;2,5", "fac", 2.5),
    ("comma, tab table", "name\tfac\nA\t2,5", "fac", 2.5),
    ("comma, quoted", 'name,fac\nA,"2,5"', "fac", 2.5),
    ("both signs", "name;fac\nA;1.234,5", "fac", 1234.5),
    ("both signs, the other way", "name;fac\nA;1,234.5", "fac", 1234.5),
    ("text behind the number", "name;fac\nA;2,5 abc", "fac", None),
    ("a unit on a plain number", "name;fac\nA;3 mm", "fac", None),
    ("a part of a whole number", "name;n\nA;3,7", "n", None),
    ("control, length", "name;len\nA;12.5 mm", "len", 12.5),
    ("comma, length", "name;len\nA;12,5 mm", "len", 12.5),
    ("comma, length, unit in the head", "name;len [mm]\nA;12,5", "len", 12.5),
)


def tables():
    for label, table, name, want in TABLE:
        model = Model()
        model.ok("PARAM.REGISTER", name="fac", value=Quantity(1.0, ""))
        model.ok("PARAM.REGISTER", name="n", value=3, type="integer")
        model.ok("PARAM.REGISTER", name="len", value=mm(100))
        read = model.run("PARAM.CONFIG.FROM_TABLE", table=table)
        if read.succeeded:
            model.ok("PARAM.CONFIG.ACTIVATE", name="A")
        has = model.row(name)["value"] if read.succeeded else None
        check(has == want, "%s: %r gives %s, should be %s" % (label, table.split("\n")[1], has,
                                                             "refused" if want is None else want))
        close()


SIGNS = {"en_US": (".", ","), "en_IN": (".", ","), "de_DE": (",", "."), "de_CH": (".", "\u2019"),
         "fr_FR": (",", "\u202f")}  # decimal sign, group sign


def helper():
    """The one reader: read(text, decimal, group, window_decimal) -> float, ValueError when it is refused."""
    from p38_number_cases import CASES

    try:
        from foamcad.cad.number_text import read
    except ImportError as why:
        check(False, "foamcad/cad/number_text.py reads every case (%s)" % why)
        return
    for locale, window, text, want in CASES:
        try:
            has = read(text, *SIGNS[locale], SIGNS[window][0])
        except ValueError:
            has = None
        check(has == want, "%s/%s %a gives %s, should be %s" % (locale, window, text, has, want))


def points():
    want = [(1.5, 2.5, 3.5), (10.5, 2.5, 3.5), (20.5, 9.5, 3.5)]
    lines = lambda sep, sign: "\n".join(sep.join(str(v).replace(".", sign) for v in p) for p in want)  # noqa: E731
    path = Path(tempfile.mkdtemp(prefix="p38 points ")) / "points.txt"
    for label, text in (("control, point and comma list", lines(",", ".")), ("semicolon", lines(";", ",")),
                        ("tab", lines("\t", ",")), ("space", lines(" ", ","))):
        path.write_text(text, encoding="utf-8")
        model = Model()
        result = model.run("CAD.CURVE.FROM_FILE", path=str(path), kind="polyline", name="C")
        curve = model.doc.getObject("C")
        has = [tuple(round(x, 6) for x in v.Point) for v in curve.Shape.Vertexes] if result.succeeded and curve else None
        check(has == want, "points, %s: %s" % (label, has if has else result.message[:120]))
        close()
    path.unlink()
    path.parent.rmdir()


def main():
    for part in (helper, tables, points):
        try:
            part()
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            check(False, "%s raised" % part.__name__)
            close()
    print("\nRESULT: %s (%d failed)" % ("FAIL" if _failures else "PASS", len(_failures)))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    sys.exit(main())
