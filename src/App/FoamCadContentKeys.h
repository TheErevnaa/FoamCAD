// SPDX-License-Identifier: LGPL-2.1-or-later
// FoamCAD (FoamMesh hand-off F10): the content keys of the encrypted .foamcad container, the one C++ copy.
//
// Header only and free of any FoamCAD dependency, so the core (App/Document.cpp) and the Explorer thumbnail
// provider (Tools/ThumbnailProvider) read the same table. The Python copy is
// Mod/FoamCAD/foamcad/publish/foammesh_content_keys.py; Test/test_fmh_b_container.py fails when the two differ.
// Never log a key and never write one into a document.

#ifndef APP_FOAMCADCONTENTKEYS_H
#define APP_FOAMCADCONTENTKEYS_H

#include <cstdint>

namespace FoamCadContentKeys
{
// key id -> 256-bit content key, base64; nullptr for an unknown id
inline const char* keyBase64(std::uint32_t keyId)
{
    switch (keyId) {
        case 1:
            return "+NTUvxfEHKXOs7SbeEnOYAUEpNALxBl2uBlHttBI2Zc=";
        default:
            return nullptr;
    }
}
}  // namespace FoamCadContentKeys

#endif  // APP_FOAMCADCONTENTKEYS_H
