// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2011 Werner Mayer <wmayer[at]users.sourceforge.net>     *
 *                                                                         *
 *   This file is part of the FreeCAD CAx development system.              *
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
 *   You should have received a copy of the GNU Library General Public     *
 *   License along with this library; see the file COPYING.LIB. If not,    *
 *   write to the Free Software Foundation, Inc., 59 Temple Place,         *
 *   Suite 330, Boston, MA  02111-1307, USA                                *
 *                                                                         *
 ***************************************************************************/

#ifndef PARTGUI_SOBREPFACESET_H
#define PARTGUI_SOBREPFACESET_H

#include <Inventor/fields/SoMFInt32.h>
#include <Inventor/fields/SoSFInt32.h>
#include <Inventor/nodes/SoIndexedFaceSet.h>
#include <memory>
#include <vector>
#include <Gui/Selection/SoFCSelectionContext.h>
#include <Mod/Part/PartGlobal.h>


class SoCoordinate3;
class SoGLCoordinateElement;
class SoTextureCoordinateBundle;

namespace Part
{
struct DisplayMesh;
}


namespace PartGui
{

class ViewProviderPartExt;

/**
 * First some words to the history and the reason why we have this class:
 * In older FoamCAD versions we had an own Inventor node for each sub-element of a shape with its
 * own highlight node. For more complex objects the number of nodes increased dramatically with the
 * result that interactions with such objects was almost impossible because every little rotation or
 * hovering caused a very time consuming redraw. The most time consuming part was not the OpenGL
 * calls to render the elements but the traversal of these many nodes.
 *
 * So, the idea was to have one node that handles all faces of a shape, one node that handles all
 * edges and another node that handles the vertexes. And each of these nodes manages the
 * highlighting and selection itself.
 *
 * Now to SoBrepFaceSet in detail:
 * The most complex nodes of them is SoBrepFaceSet because it adds some extra logic for the handling
 * of faces. As you can see this class also has the attribute partIndex which is an array of
 * integers. This basically expresses the logical grouping of the faces in the coordIndex field --
 * the parts. This means that a part in SoBrepFaceSet corresponds to a face in a shape object. Each
 * part value gives you the number of triangles a certain face consists of. That's also the reason
 * why SoBrepFaceSet only renders triangles. If you want a quad to be rendered than create two
 * triangles and set the corresponding part number to 2.
 *
 * Example:
 * Let's say you have a shape with two faces. When meshing face 1 it creates 10 triangles and face 2
 * creates 5 triangles. Then the partIndex attribute would be the array [10,5].
 *
 * Highlighting/selection:
 * The highlightIndex now defines which part of the shape must be highlighted. So, in the above
 * example it can have the values 0, 1, or -1 (i.e. no highlighting). The highlightIndex is a
 * SoSFInt32 field because only one part can be highlighted at a moment while selectionIndex is a
 * SoMFInt32 field because several parts can be selected at a time. All the logic how to do the
 * rendering is done inside renderHighlight()/renderSelection().
 *
 * Actually you can access the highlightIndex directly or you can apply a SoHighlightElementAction
 * on it. And don't forget: if you do some mouse picking and you got a SoFaceDetail then use
 * getPartIndex() to get the correct part.
 *
 * As an example how to use the class correctly see ViewProviderPartExt::updateVisual().
 */
class PartGuiExport SoBrepFaceSet: public SoIndexedFaceSet
{
    using inherited = SoIndexedFaceSet;

    SO_NODE_HEADER(SoBrepFaceSet);

public:
    static void initClass();
    SoBrepFaceSet();

    void setViewProvider(ViewProviderPartExt* vp)
    {
        viewProvider = vp;
    }

    SoMFInt32 partIndex;

    /** FoamCAD (BUG-4471): a coarser mesh of the same faces (same part count), drawn instead of the full one only
     * while the view moves (SoFCInteractiveElement: orbit, pan or zoom drags, spins and view animations). At rest
     * nothing changes. `expected` says one is on its way (or set): from then on GLRender reads the interactive
     * element, so the render caches above hold one picture per mode. Set to nullptr whenever the arrays change.
     */
    void setMovingMesh(std::shared_ptr<const Part::DisplayMesh> mesh, bool expected = false);
    /// FoamCAD (BUG-4471): GL passes that drew a moving mesh (all face sets; for the display statistics)
    static unsigned long long movingDraws();
    /** FoamCAD (BUG-2226/4471): the plain draw sends its triangles as vertex arrays (one glDrawElements per face)
     * instead of one glNormal/glVertex call pair per corner. Same vertices, normals, materials and order, so the
     * picture is the same; on by default. `setFaceArrays(false)` restores the per-corner draw (for the 0-pixel check).
     */
    static void setFaceArrays(bool on);
    static bool faceArrays();
    /// FoamCAD (BUG-2226/4471): plain draws sent as vertex arrays (all face sets; for the display statistics)
    static unsigned long long arrayDraws();
    /** FoamCAD BUG-2226 (R31): computeBBox's result made with the mesh (Part::DisplayMesh::computeFaceBounds), for
     * the coordIndex just set and the coordinates `coordinates` holds now. computeBBox uses it while neither node
     * has changed since (node ids) and works it out itself otherwise.
     */
    void presetBBox(const float bounds[6], const float sum[3], int32_t corners, const SoCoordinate3* coordinates);

protected:
    ~SoBrepFaceSet() override;
    void GLRender(SoGLRenderAction* action) override;
    void GLRenderBelowPath(SoGLRenderAction* action) override;
    void doAction(SoAction* action) override;
    SoDetail* createTriangleDetail(
        SoRayPickAction* action,
        const SoPrimitiveVertex* v1,
        const SoPrimitiveVertex* v2,
        const SoPrimitiveVertex* v3,
        SoPickedPoint* pp
    ) override;
    void generatePrimitives(SoAction* action) override;
    void rayPick(SoRayPickAction* action) override;
    void getBoundingBox(SoGetBoundingBoxAction* action) override;
    void computeBBox(SoAction* action, SbBox3f& box, SbVec3f& center) override;

private:
    enum Binding
    {
        OVERALL = 0,
        PER_PART,
        PER_PART_INDEXED,
        PER_FACE,
        PER_FACE_INDEXED,
        PER_VERTEX,
        PER_VERTEX_INDEXED,
        NONE = OVERALL
    };
    Binding findMaterialBinding(SoState* const state) const;
    Binding findNormalBinding(SoState* const state) const;
    void renderShape(
        SoGLRenderAction* action,
        SbBool hasVBO,
        const SoGLCoordinateElement* const vertexlist,
        const int32_t* vertexindices,
        int num_vertexindices,
        const int32_t* partindices,
        int num_partindices,
        const SbVec3f* normals,
        const int32_t* normindices,
        SoMaterialBundle* const materials,
        const int32_t* matindices,
        SoTextureCoordinateBundle* const texcoords,
        const int32_t* texindices,
        const int nbind,
        const int mbind,
        SbBool texture
    );

    using SelContext = Gui::SoFCSelectionContextEx;
    using SelContextPtr = Gui::SoFCSelectionContextExPtr;

    void renderHighlight(SoGLRenderAction* action, SelContextPtr);
    void renderSelection(SoGLRenderAction* action, SelContextPtr, bool push = true);

    bool overrideMaterialBinding(SoGLRenderAction* action, SelContextPtr ctx, SelContextPtr ctx2);
    /** FoamCAD BUG-1291: draw the opaque parts of a part-wise transparent shape with depth writes first. */
    bool renderOpaqueParts(SoGLRenderAction* action, SoMaterialBundle* mb);
    /** FoamCAD BUG-4471: while the view moves, draw the moving mesh instead of the full one; false = not drawn. */
    bool renderMoving(SoGLRenderAction* action, SoMaterialBundle* mb, bool selectionContext);
    /** FoamCAD BUG-2226/4471: the plain (whole-shape, untextured, non-VBO) draw as vertex arrays; false = not drawn
     * (the per-corner loop then draws it). */
    bool renderArrays(
        SoGLRenderAction* action,
        const SoGLCoordinateElement* vertexlist,
        const int32_t* vertexindices,
        int num_vertexindices,
        const int32_t* partindices,
        int num_partindices,
        const SbVec3f* normals,
        const int32_t* normindices,
        SoMaterialBundle* materials,
        const int32_t* matindices,
        int nbind,
        int mbind
    );

#ifdef RENDER_GLARRAYS
    void renderSimpleArray();
    void renderColoredArray(SoMaterialBundle* const materials);
#endif

private:
#ifdef RENDER_GLARRAYS
    std::vector<int32_t> index_array;
    std::vector<float> vertex_array;
#endif
    SelContextPtr selContext;
    SelContextPtr selContext2;
    std::vector<int32_t> matIndex;
    std::vector<uint32_t> packedColors;
    uint32_t packedColor;
    Gui::SoFCSelectionCounter selCounter;

    // Define some VBO pointer for the current mesh
    class VBO;
    std::unique_ptr<VBO> pimpl;

    // backreference to viewprovider that owns this node
    ViewProviderPartExt* viewProvider = nullptr;

    // FoamCAD (BUG-4471), see setMovingMesh
    std::shared_ptr<const Part::DisplayMesh> movingMesh;
    bool movingExpected = false;
    int movingForIndices = 0;  ///< coordIndex size the moving mesh was set for (another writer drops it)

    // FoamCAD (BUG-2226/4471), see renderArrays: the triangle corners of coordIndex, per face rebased on the face's
    // lowest vertex, so each glDrawElements reads only that face's vertices.
    struct ArrayRun
    {
        uint32_t first;   ///< first corner in arrayCorners
        uint32_t count;   ///< corners (3 per triangle)
        int32_t base;     ///< lowest vertex of the run
        int32_t part;     ///< material slot (the part index; partIndex size for corners after the last part)
    };
    std::vector<uint32_t> arrayCorners;
    std::vector<ArrayRun> arrayRuns;
    SbUniqueId arrayKey = 0;   ///< node id the arrays were made for (0 = none)
    int arrayVertexCount = -1;  ///< coordinate count they were checked against
    int32_t arrayMaxVertex = -1;
    SbUniqueId vboDeferredFor = 0;  ///< BUG-2226 (R31): node id whose first buffer slice waited a frame
    SbUniqueId presetFor = 0;        ///< BUG-2226 (R31): node id presetBBox was given for (0 = none)
    SbUniqueId presetCoordsFor = 0;  ///< and the coordinate node's id then
    int presetNumCoords = 0;
    float presetBounds[6] = {0.0f, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f};
    float presetSum[3] = {0.0f, 0.0f, 0.0f};
    int32_t presetCorners = 0;
};

}  // namespace PartGui

#endif  // PARTGUI_SOBREPFACESET_H
