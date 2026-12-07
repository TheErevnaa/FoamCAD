# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q12 fixture: a 20-part assembly with repeated parts, built through the facade.

Five distinct parts, 20 occurrences: 1 Base plate, 4 Posts, 8 Bolts, 4 Caps, 3 Pins.  The expected quantities
below are the fixture's own numbers; nothing is read back from the code under test.
"""

from __future__ import annotations

from uuid import uuid4

QUANTITIES = {"Base": 1, "Post": 4, "Bolt": 8, "Cap": 4, "Pin": 3}
TOTAL = sum(QUANTITIES.values())  # 20


def build(facade, mm, run, ok=None):
    """Create the five parts and the assembly; returns (assembly name, {part: [link names]})."""
    check = ok or (lambda label, result: result)
    check("Base", run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Base", length=mm(120), width=mm(80), height=mm(10)))
    check("Post", run(facade, "CAD.PRIMITIVE.CREATE", kind="cylinder", name="Post", radius=mm(6), height=mm(40)))
    check("Bolt", run(facade, "CAD.PRIMITIVE.CREATE", kind="cylinder", name="Bolt", radius=mm(2.5), height=mm(14)))
    check("Cap", run(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Cap", length=mm(16), width=mm(16), height=mm(4)))
    check("Pin", run(facade, "CAD.PRIMITIVE.CREATE", kind="cylinder", name="Pin", radius=mm(1.5), height=mm(30)))
    asm = run(facade, "CAD.ASSEMBLY.CREATE", name="Machine").created[0].identifier
    links = {name: [] for name in QUANTITIES}

    def insert(part, x, y, z):
        res = run(facade, "CAD.ASSEMBLY.INSERT", assembly=asm, source=part, name="%s_%d" % (part, len(links[part]) + 1),
                  position=[mm(x), mm(y), mm(z)])
        links[part].append(res.created[0].identifier)
        return res

    insert("Base", 0, 0, 0)
    for x, y in ((20, 20), (100, 20), (20, 60), (100, 60)):
        insert("Post", x, y, 10)
        insert("Cap", x - 8, y - 8, 50)
    for i in range(8):
        insert("Bolt", 12 + 14 * i, 40, 10)
    for i in range(3):
        insert("Pin", 40 + 20 * i, 40, 10)
    return asm, links
