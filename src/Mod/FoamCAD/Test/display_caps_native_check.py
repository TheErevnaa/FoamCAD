# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2271 / BUG-2276 native check: the r13 profile upgrade against the real ParameterGrp.

Run: FoamCADCmd Test/display_caps_native_check.py   (headless; touches only a scratch parameter tree)

A profile carried over from an older build holds Document/UseFCBakExtension=0 and the r11 display caps
(0.5 mm / 15 deg). The upgrade must move exactly those to the dated-backup default and the r12 caps,
read back through the real `GetContents()` value types, and leave a user's own values alone.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
from changeset_canon import check, finish  # noqa: E402
from foamcad.support import defaults  # noqa: E402

SCRATCH = "User parameter:BaseApp/Scratch2271"


def scratch(path):
    return FoamApp.ParamGet(path.replace("User parameter:BaseApp/Preferences", SCRATCH, 1))


def wipe():
    for path in list(defaults.groups()) + [defaults.MARKER_GROUP]:
        group = scratch(path)
        for kind, name, _ in group.GetContents() or ():
            {"Boolean": group.RemBool, "Integer": group.RemInt, "Float": group.RemFloat,
             "String": group.RemString}.get(kind, lambda n: None)(name)


DOC, PART = defaults.DOCUMENT_GROUP, defaults.PART_GROUP
BAK, CAP, ANG = "UseFCBakExtension", "MeshDeviationMaxAbsolute", "MeshAngularDeflectionMax"

wipe()
# 1. the real value type GetContents reports for a Boolean is understood by the replace rule
scratch(DOC).SetBool(BAK, False)
rows = {str(r[1]): r[2] for r in scratch(DOC).GetContents()}
check(defaults._replaceable(next(s for s in defaults.DEFAULTS if s.name == BAK), rows[BAK]),
      "GetContents value %r (%s) of a stored False is recognised as the old seed" % (rows[BAK], type(rows[BAK]).__name__))

# 2. an r12 profile carried over from an old build moves to the dated backup name
scratch(PART).SetFloat(CAP, 2.0)
scratch(PART).SetFloat(ANG, 5.0)
marker = scratch(defaults.MARKER_GROUP)
marker.SetString(defaults.SEED_MARKER, "r12")
written = defaults.apply_defaults(scratch, marker)
# the product rule (BUG-2463): a seed sets a key once -- every setting added after r12 whose key the
# profile does not hold is seeded; of the keys the profile holds, only an earlier seed's value is rewritten
later = defaults.REVISIONS[defaults.REVISIONS.index("r12") + 1:]
expected = [s.name for s in defaults.DEFAULTS if s.since in later and (s.name == BAK or s.name not in (CAP, ANG))]
check([s.name for s in written] == expected,
      "an r12 profile gets %s rewritten and the later seeds once, nothing else (%s)" % (BAK, [s.name for s in written]))
check(scratch(DOC).GetBool(BAK, False) is True, "UseFCBakExtension is now on")
check(marker.GetString(defaults.SEED_MARKER) == defaults.PROFILE_REVISION, "the marker is restamped")

# 3. an r11 profile holding the r11 caps moves to the r12 caps; its own values stay
wipe()
scratch(DOC).SetBool(BAK, True)
scratch(PART).SetFloat(CAP, 0.5)
scratch(PART).SetFloat(ANG, 15.0)
marker = scratch(defaults.MARKER_GROUP)
marker.SetString(defaults.SEED_MARKER, "r11")
defaults.apply_defaults(scratch, marker)
check(abs(scratch(PART).GetFloat(CAP, 0) - 2.0) < 1e-9, "r11's 0.5 mm sag cap became 2 mm")
check(abs(scratch(PART).GetFloat(ANG, 0) - 5.0) < 1e-9, "r11's 15 deg angle cap became 5 deg")
wipe()
scratch(PART).SetFloat(CAP, 0.3)
scratch(PART).SetFloat(ANG, 12.0)
marker = scratch(defaults.MARKER_GROUP)
marker.SetString(defaults.SEED_MARKER, "r11")
defaults.apply_defaults(scratch, marker)
check(abs(scratch(PART).GetFloat(CAP, 0) - 0.3) < 1e-9 and abs(scratch(PART).GetFloat(ANG, 0) - 12.0) < 1e-9,
      "a user's own finer caps are kept")

# 4. the live profile carries the r12 caps or a user's own finer ones
live = FoamApp.ParamGet(PART)
cap, ang = live.GetFloat(CAP, 0.0), live.GetFloat(ANG, 0.0)
check(0 < cap <= 2.0 and 0 < ang <= 5.0, "live profile caps are r12-or-finer (cap=%s ang=%s)" % (cap, ang))
# 5. a seed never rewrites a user's own value on a later start (BUG-2463: A3-04, A3-20 and every later seed)
wipe()
marker = scratch(defaults.MARKER_GROUP)
defaults.apply_defaults(scratch, marker)                      # first start: everything seeded once
own = {}
for s in defaults.DEFAULTS:
    group, setter = scratch(s.group), defaults.SETTERS[s.kind]
    mine = {"Boolean": lambda v: not v, "String": lambda v: "user-" + str(v), "Float": lambda v: float(v) + 0.25,
            "Integer": lambda v: int(v) + 1}[s.kind](s.value)
    getattr(group, setter)(s.name, mine)
    own[s.name] = (s, mine)
again = defaults.apply_defaults(scratch, marker)              # restart
getter = {"Boolean": "GetBool", "String": "GetString", "Float": "GetFloat", "Integer": "GetInt"}
kept = [name for name, (s, mine) in own.items() if getattr(scratch(s.group), getter[s.kind])(s.name) == mine]
check(not again and sorted(kept) == sorted(own),
      "a restart writes nothing and every user-changed seeded value survives (wrote %s; kept %d of %d)"
      % ([s.name for s in again], len(kept), len(own)))
wipe()
FoamApp.ParamGet("User parameter:BaseApp").RemGroup("Scratch2271")
finish("display_caps_native_check")
