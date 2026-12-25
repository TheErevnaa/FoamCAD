# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every export format writes a body where the model shows it, whatever container holds it (PLAN-038 F-9-5, F-9-8).

One line for each format and container, for the whole model and for the bodies picked by name. The place is calculated,
not read from the model. Controls: the loose body, the part at the origin and the moved Body are right before the cure.

Run: Distribution/run_checks.py --filter p38_export_position_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import p38_export_cases as cases  # noqa: E402
from p38_export_cases import CONTAINERS, LINKS, Model, around, check, file_box, near, short  # noqa: E402


def table(models, picked):
    for name, build in models.items():
        model = Model(build)
        wanted = around(model.truth.values())
        for ext in cases.OPERATIONS:
            if ext == "ifc":
                continue  # p38_ifc_export_check, element by element
            label = "%s, %s, %s" % (name, "picked" if picked else "whole model", ext)
            result, path = model.export(ext, **({"objects": list(model.truth)} if picked else {}))
            if not result.succeeded:
                check(label, False, "refused: %s" % result.message)
                continue
            found = file_box(path)
            check(label, near(found, wanted), "%s, the model shows %s" % (short(found), short(wanted)))
        model.close()


def whole():
    table(CONTAINERS, False)


def picked():
    table({**CONTAINERS, **LINKS}, True)


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in sys.argv[1:]):
    raise SystemExit(cases.finish([whole, picked]))
