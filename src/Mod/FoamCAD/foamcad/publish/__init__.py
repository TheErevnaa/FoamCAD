# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Publication Service (Master Plan FC9, §16.4, §17, Contract E).

The only authority permitted to create an immutable downstream package
(§15.1). Every package leaves FoamCAD through here, which
makes this the last place a `Face17` can be caught before it becomes somebody
else's problem.

`publication/manifest.py` already held the manifest model and the Contract E
token gate, both tested; this package is the operations that reach them, plus
the geometry writing they need.

Unlike `naming`, this one is an adapter: it calls the kernel to export exact
geometry and to tessellate. See `Test/test_layering.py` for what that costs.
"""

from .handlers import HANDLERS, PublishError, register_all

__all__ = ["HANDLERS", "PublishError", "register_all"]
