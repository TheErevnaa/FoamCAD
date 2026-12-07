// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2026 FoamCAD contributors                               *
 *                                                                         *
 *   This file is part of the FoamCAD CAx development system.              *
 *                                                                         *
 *   This library is free software; you can redistribute it and/or         *
 *   modify it under the terms of the GNU Library General Public           *
 *   License as published by the Free Software Foundation; either          *
 *   version 2 of the License, or (at your option) any later version.      *
 *                                                                         *
 *   This library  is distributed in the hope that it will be useful,      *
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of        *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the         *
 *   GNU Library General Public License for more details.                  *
 *                                                                         *
 *   You should have received a copy of the GNU Library General Public    *
 *   License along with this library; see the file COPYING.LIB. If not,    *
 *   write to the Free Software Foundation, Inc., 59 Temple Place,         *
 *   Suite 330, Boston, MA  02111-1307, USA                                *
 *                                                                         *
 ***************************************************************************/

// PLAN-019 P4: the arrays the 3D view's Coin nodes hold, built without Coin or Qt so that a
// background thread and the worker process can build them (see PartGui::DisplayApplyQueue).

#ifndef PART_DISPLAYMESH_H
#define PART_DISPLAYMESH_H

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include <TopoDS_Shape.hxx>

#include <Mod/Part/PartGlobal.h>

namespace Part
{

/// Everything the display mesh depends on besides the shape. Equal params + equal shape give equal arrays.
struct DisplayMeshParams
{
    double deviation = 0.5;        ///< ViewProviderPartExt::Deviation (percent of the bounding box size)
    double angularDeg = 28.5;      ///< ViewProviderPartExt::AngularDeflection (degrees)
    bool normalsFromUV = false;    ///< ViewProviderPartExt::NormalsFromUV
    double maxDeflection = 0.0;    ///< Mod/Part/MeshDeviationMaxAbsolute in mm (BUG-2167), 0 = off
    double maxAngularDeg = 0.0;    ///< Mod/Part/MeshAngularDeflectionMax in degrees (BUG-2268), 0 = off

    bool operator==(const DisplayMeshParams& o) const
    {
        return deviation == o.deviation && angularDeg == o.angularDeg
            && normalsFromUV == o.normalsFromUV && maxDeflection == o.maxDeflection
            && maxAngularDeg == o.maxAngularDeg;
    }
    /// The angular deflection the mesher uses: AngularDeflection, capped by maxAngularDeg when that is set.
    /// BUG-2268: the cap reaches the values every saved object carries, not just new objects.
    double effectiveAngularDeg() const
    {
        return maxAngularDeg > 0.0 && maxAngularDeg < angularDeg ? maxAngularDeg : angularDeg;
    }
    bool operator!=(const DisplayMeshParams& o) const
    {
        return !(*this == o);
    }
    /// The parameters a view provider created now would use (reads Mod/Part preferences; GUI or Python thread).
    PartExport static DisplayMeshParams fromPreferences();
};

/// Plain copies of what ViewProviderPartExt puts into its SoCoordinate3/SoNormal/SoBrepFaceSet/
/// SoBrepEdgeSet/SoBrepPointSet nodes.
struct PartExport DisplayMesh
{
    std::vector<float> coords;        ///< 3 per node: face nodes, then free-edge nodes, then vertices
    std::vector<float> normals;       ///< 3 per face node, normalised
    std::vector<int32_t> faceIndex;   ///< 4 per triangle: 3 node indexes and -1 (SO_END_FACE_INDEX)
    std::vector<int32_t> partIndex;   ///< triangles of FaceN, one entry per face (0 = not meshed)
    std::vector<int32_t> lineIndex;   ///< edge polylines in EdgeN order, each closed by -1
    int32_t vertexStart = 0;          ///< index of Vertex1 in coords (SoBrepPointSet::startIndex)
    /// FoamCAD BUG-2226 (R31): what SoBrepFaceSet::computeBBox derives from coords and faceIndex (the box of every
    /// indexed corner, the float sum of those corners in index order and their count, for the centre), made with the
    /// mesh, off the GUI thread: the plate900 face set took 13.6 ms to do it in the first frame. Not kept in the
    /// blob (false after fromBlob), false too when an index is past the coordinates (computeBBox then asks Coin).
    bool faceBoundsValid = false;
    float faceBounds[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f};  ///< xmin ymin zmin xmax ymax zmax
    float faceSum[3] = {0.0f, 0.0f, 0.0f};
    int32_t faceCorners = 0;
    void computeFaceBounds();
    double deflection = 0.0;          ///< effective linear deflection used (mm)
    double angularDeg = 0.0;

    /// Wall time of the build stages in ms (not part of the blob).
    struct Timing
    {
        double copyMs = 0.0;
        double boundsMs = 0.0;
        double meshMs = 0.0;
        double fillMs = 0.0;
    } timing;

    size_t bytes() const;

    /// Binary form, see kBlobHeaderBytes in DisplayMesh.cpp (little endian, raw arrays after a 72 byte header).
    std::string toBlob() const;
    /// Throws Base::ValueError on a malformed blob.
    static std::shared_ptr<DisplayMesh> fromBlob(const char* data, size_t size);
};

/**
 * Meshes `shape` and fills a DisplayMesh; the code of the former ViewProviderPartExt::setupCoinGeometry.
 *
 * With copyFirst the topology is copied (BRepBuilderAPI_Copy) and the copy is meshed, so `shape` is not
 * written to and the call may run on any thread. Without it `shape` is cleaned and meshed in place.
 * Returns an empty mesh for an empty shape and nullptr if `cancel` became true (a half-built mesh is dropped).
 */
PartExport std::shared_ptr<DisplayMesh> buildDisplayMesh(
    const TopoDS_Shape& shape,
    const DisplayMeshParams& params,
    bool copyFirst = false,
    bool deepCopyGeometry = false,
    const std::atomic<bool>* cancel = nullptr,
    TopoDS_Shape* meshedCopy = nullptr  ///< with copyFirst: receives the meshed copy (ViewProviderPartExt adopts its triangulations)
);

/**
 * BUG-2624: a rough node count of the display mesh `params` give `shape`, without meshing it (curved faces only;
 * within a small factor). ViewProviderPartExt builds meshes above Mod/Part/BackgroundMeshNodes off the GUI thread
 * however few faces they have.
 */
PartExport double estimateDisplayMeshNodes(const TopoDS_Shape& shape, const DisplayMeshParams& params);

/**
 * Process-wide LRU cache of display meshes, keyed on the identity of the shape's TShape (plus its orientation)
 * and the mesh parameters. An entry holds a handle to the shape, so the TShape address cannot be reused while
 * the entry lives. Thread safe.
 */
class PartExport DisplayMeshCache
{
public:
    struct Stats
    {
        size_t entries = 0;
        size_t bytes = 0;
        size_t budget = 0;
        uint64_t hits = 0;
        uint64_t misses = 0;
        uint64_t evictions = 0;
    };

    /// FoamCAD (W7-X30b): entries an insert or purge took out. Their handles may be the last ones of a whole
    /// topology (freeing one took ~100 ms of GUI turn), so a GUI caller lets another thread drop them.
    using Released = std::vector<std::pair<TopoDS_Shape, std::shared_ptr<const DisplayMesh>>>;

    static DisplayMeshCache& instance();

    std::shared_ptr<const DisplayMesh> find(const TopoDS_Shape& shape, const DisplayMeshParams& params);
    /// `released`, if given, receives the entries taken out instead of freeing them here.
    void insert(
        const TopoDS_Shape& shape,
        const DisplayMeshParams& params,
        std::shared_ptr<const DisplayMesh> mesh,
        Released* released = nullptr
    );
    /// Memory budget in bytes; 0 switches the cache off (and empties it).
    void setBudget(size_t bytes);
    /// Drops entries whose shape nothing else references any more (into `released`, if given).
    void purgeOrphans(Released* released = nullptr);
    void clear();
    Stats stats() const;

private:
    DisplayMeshCache();
    ~DisplayMeshCache();
    DisplayMeshCache(const DisplayMeshCache&) = delete;
    DisplayMeshCache& operator=(const DisplayMeshCache&) = delete;

    struct Impl;
    std::unique_ptr<Impl> impl;
};

}  // namespace Part

#endif  // PART_DISPLAYMESH_H
