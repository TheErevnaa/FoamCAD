# SPDX-License-Identifier: LGPL-2.1-or-later
"""Write the texture gallery's maps (PLAN-028 PI): colour, normal and roughness PNGs of every gallery picture.

    python Distribution/make_textures.py <output folder>

The build runs this once (CMakeLists, target FoamCADTextures) into ``<build>/Mod/FoamCAD/Resources/textures``;
``foamcad/scene/textures.py`` loads those files, so opening the gallery draws nothing. Deterministic: the same
bytes every run (``foamcad/scene/texture_gen.py``, fixed seeds).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.scene import texture_gen  # noqa: E402


def main(folder: str) -> int:
    os.makedirs(folder, exist_ok=True)
    for name in texture_gen.STEMS:
        maps = texture_gen.maps(name, texture_gen.SHIPPED_PIXELS)
        for kind, file_name in texture_gen.map_files(name).items():
            path = os.path.join(folder, file_name)
            with open(path + ".part", "wb") as handle:
                handle.write(texture_gen.png(maps[kind]))
            os.replace(path + ".part", path)
    print("textures written to", folder)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
