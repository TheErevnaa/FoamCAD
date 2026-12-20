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

#include <FCConfig.h>

#ifndef FC_OS_WIN32
# ifndef GL_GLEXT_PROTOTYPES
#  define GL_GLEXT_PROTOTYPES 1
# endif
#endif

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <limits>
#include <map>
#include <thread>
#include <unordered_map>
#include <vector>
#include <Inventor/SoPickedPoint.h>
#include <Inventor/SoPrimitiveVertex.h>
#include <Inventor/actions/SoGetBoundingBoxAction.h>
#include <Inventor/actions/SoGLRenderAction.h>
#include <Inventor/SbLine.h>
#include <Inventor/actions/SoRayPickAction.h>
#include <Inventor/bundles/SoMaterialBundle.h>
#include <Inventor/nodes/SoCoordinate3.h>
#include <Inventor/bundles/SoTextureCoordinateBundle.h>
#include <Inventor/elements/SoLazyElement.h>
#include <Inventor/elements/SoOverrideElement.h>
#include <Inventor/elements/SoDrawStyleElement.h>
#include <Inventor/elements/SoCoordinateElement.h>
#include <Inventor/elements/SoGLCoordinateElement.h>
#include <Inventor/elements/SoGLCacheContextElement.h>
#include <Inventor/elements/SoGLVBOElement.h>
#include <Inventor/elements/SoNormalElement.h>
#include <Inventor/errors/SoDebugError.h>
#include <Inventor/details/SoFaceDetail.h>
#include <Inventor/misc/SoState.h>
#include <Inventor/misc/SoContextHandler.h>
#include <Inventor/elements/SoCacheElement.h>
#include <Inventor/elements/SoTextureEnabledElement.h>

#include <QOpenGLWidget>
#include <QTimer>

#ifdef FC_OS_WIN32
# include <windows.h>
# include <GL/gl.h>
# include <GL/glext.h>
#else
# ifdef FC_OS_MACOSX
#  include <OpenGL/gl.h>
#  include <OpenGL/glext.h>
# else
#  include <GL/gl.h>
#  include <GL/glext.h>
# endif  // FC_OS_MACOSX
#endif   // FC_OS_WIN32
// Should come after glext.h to avoid warnings
#include <Inventor/C/glue/gl.h>

#include <Base/Profiler.h>

#include <Gui/SoFCInteractiveElement.h>
#include <Gui/Selection/SoFCSelectionAction.h>
#include <Gui/Selection/SoFCUnifiedSelection.h>
#include <Gui/Inventor/So3DAnnotation.h>
#include <Mod/Part/App/DisplayMesh.h>

#include "SoBrepFaceSet.h"
#include "ViewProviderExt.h"
#include "SoBrepEdgeSet.h"


using namespace PartGui;

SO_NODE_SOURCE(SoBrepFaceSet)

#define PRIVATE(p) ((p)->pimpl)

namespace
{
// FoamCAD BUG-4500: a vertex buffer pays off on a large shape only. Smaller ones (the 292-triangle bodies of a
// 400-link scene) draw faster in immediate mode, as they did before UseVBO became the default.
constexpr int kVboMinTriangles = 2048;
// A buffer is built in slices across frames: at most kVboSliceMs per frame (12 ms until run 6t). When the rest of the last frame took
// over kVboFastFrameMs (a slow scene, such as 2000 bodies drawn in immediate mode), a slice may take that excess too,
// capped, so the scene converges in a few frames. Until a shape's buffer is complete the shape draws in immediate
// mode, so every frame shows the full mesh.
constexpr double kVboSliceMs = 6.0;
constexpr double kVboFastFrameMs = 40.0;
constexpr double kVboMaxSliceMs = 1000.0;
constexpr int kVboClockEvery = 1024;  // triangles between clock reads
// FoamCAD BUG-4500 (run 6t): the next build frame comes this long after the last one, not in the same event-loop
// pass. Back-to-back frames (a 0 ms timer, then update) each drew the whole incomplete shape in immediate mode and
// uploaded a 12 ms slice, and the driver paid for both at the next makeCurrent (wglMakeCurrent -> DrvReleaseContext):
// on the 56,000-triangle pavilion one GUI turn of 20-183 ms right after the mesh was applied. Paced, the upload is
// spread over the frames of the adopt phase in 6 ms slices, and the heartbeat, input and adopt slices run between.
constexpr int kVboRedrawGapMs = 16;

struct VboVertex
{
    float pos[3];
    float normal[3];
    unsigned char rgba[4];
};
static_assert(sizeof(VboVertex) == 28, "VboVertex must be tightly packed");

// FoamCAD BUG-1673 (exact): the buffer is indexed. Corners with the same bytes (position, normal, colour) share one
// vertex, so a tessellation sends each vertex about once instead of once per triangle corner: on the 2000-body
// exact assembly (26.6 M triangles) the unindexed buffers read about 80 M vertices (2.2 GB) a frame.
struct VboVertexHash
{
    std::size_t operator()(const VboVertex& v) const noexcept
    {
        uint32_t w[7];
        std::memcpy(w, &v, sizeof(w));
        uint64_t h = 1469598103934665603ULL;
        for (uint32_t x : w) {
            h ^= x;
            h *= 1099511628211ULL;
        }
        return static_cast<std::size_t>(h ^ (h >> 29));
    }
};

struct VboVertexEq
{
    bool operator()(const VboVertex& a, const VboVertex& b) const noexcept
    {
        return std::memcmp(&a, &b, sizeof(VboVertex)) == 0;
    }
};

// FoamCAD BUG-2226 (merge 31 regression): the corner map of a big buffer holds one node per distinct vertex (about
// 500,000 for plate900). Freeing it at the end of a build, or growing it by rehashing in the middle of a slice, cost
// tens of ms in one GUI turn. It is reserved for the shape's vertex count when a build starts, and a big one is freed
// on a short-lived thread (nothing else holds it).
constexpr std::size_t kVboMapFreeInline = 20000;

template<class Map>
void releaseCornerMap(Map& map)
{
    if (map.size() < kVboMapFreeInline) {
        Map().swap(map);
        return;
    }
    std::thread([doomed = std::move(map)]() mutable { Map().swap(doomed); }).detach();
    Map().swap(map);
}

using VboClock = std::chrono::steady_clock;

double vboMs(VboClock::time_point from, VboClock::time_point to)
{
    return std::chrono::duration<double, std::milli>(to - from).count();
}

// Per-frame build budget, shared by all face sets (GUI thread only).
struct VboFrame
{
    unsigned long long frame = ~0ULL;
    VboClock::time_point first, last;
    double spent = 0.0;
    double budget = kVboSliceMs;
    bool redrawPosted = false;

    void enter()
    {
        const auto now = VboClock::now();
        const unsigned long long current = Gui::SoGLVBOActivatedElement::frame();
        if (current != frame) {
            const double rest = frame == ~0ULL ? 0.0 : vboMs(first, last) - spent;
            budget = std::min(kVboMaxSliceMs, std::max(kVboSliceMs, rest - kVboFastFrameMs));
            frame = current;
            first = now;
            spent = 0.0;
            redrawPosted = false;
        }
        last = now;
    }
};

VboFrame& vboFrame()
{
    static VboFrame instance;
    return instance;
}
}  // namespace

class SoBrepFaceSet::VBO
{
public:
    struct Buffer
    {
        uint32_t myvbo[2];
        std::size_t vertex_array_size;
        bool updateVbo;
        bool vboLoaded;
        // BUG-4500: where a sliced build resumes
        bool building = false;
        int expected = 0;  // the num_indices the buffer is built for
        int written = 0;   // vertices in the buffer
        int indexed = 0;   // BUG-1673: indices in the element buffer (3 per triangle)
        std::unordered_map<VboVertex, uint32_t, VboVertexHash, VboVertexEq> seen;  // during a build only
        int vi = 0;        // offsets into vertexindices, partindices, matindices, normals, normalindices
        int pi_at = 0;
        int mi = 0;
        int no = 0;
        int ni = 0;
        int32_t pi = -1;
        int matnr = 0;
        int trinr = 0;
        SbVec3f n1, n2, n3;
        SbColor c1, c2, c3;
    };

    static SbBool vboAvailable;
    std::map<uint32_t, Buffer> vbomap;
    // FoamCAD BUG-2226 (R31): set by renderShape for the frame that builds the vertex-array runs; no slice then
    bool deferSlice = false;

    VBO()
    {
        SoContextHandler::addContextDestructionCallback(context_destruction_cb, this);
    }
    ~VBO()
    {
        SoContextHandler::removeContextDestructionCallback(context_destruction_cb, this);

        // schedule delete for all allocated GL resources
        std::map<uint32_t, Buffer>::iterator it;
        for (it = vbomap.begin(); it != vbomap.end(); ++it) {
            void* ptr0 = (void*)((uintptr_t)it->second.myvbo[0]);
            SoGLCacheContextElement::scheduleDeleteCallback(it->first, VBO::vbo_delete, ptr0);
            void* ptr1 = (void*)((uintptr_t)it->second.myvbo[1]);
            SoGLCacheContextElement::scheduleDeleteCallback(it->first, VBO::vbo_delete, ptr1);
        }
    }

    // BUG-4500: false when the shape is drawn in immediate mode this frame (small, or its buffer not complete yet)
    bool render(
        SoGLRenderAction* action,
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

    // BUG-4500: the shape's complete buffer is drawn for this context (renderMoving then keeps the full mesh)
    bool ready(uint32_t contextId, int num_indices) const
    {
        if (num_indices / 4 < kVboMinTriangles) {
            return false;
        }
        auto it = vbomap.find(contextId);
        return it != vbomap.end() && it->second.vboLoaded && !it->second.updateVbo
            && it->second.expected == num_indices;
    }

    static void context_destruction_cb(uint32_t context, void* userdata)
    {
        VBO* self = static_cast<VBO*>(userdata);

        std::map<uint32_t, Buffer>::iterator it = self->vbomap.find(context);
        if (it != self->vbomap.end()) {
#ifdef FC_OS_WIN32
            const cc_glglue* glue = cc_glglue_instance((int)context);
            PFNGLDELETEBUFFERSARBPROC glDeleteBuffersARB
                = (PFNGLDELETEBUFFERSARBPROC)cc_glglue_getprocaddress(glue, "glDeleteBuffersARB");
#endif
            auto& buffer = it->second;
            glDeleteBuffersARB(2, buffer.myvbo);
            self->vbomap.erase(it);
        }
    }

    static void vbo_delete(void* closure, uint32_t contextid)
    {
        const cc_glglue* glue = cc_glglue_instance((int)contextid);
        GLuint id = (GLuint)((uintptr_t)closure);
        cc_glglue_glDeleteBuffers(glue, 1, &id);
    }
};

SbBool SoBrepFaceSet::VBO::vboAvailable = false;

void SoBrepFaceSet::initClass()
{
    SO_NODE_INIT_CLASS(SoBrepFaceSet, SoIndexedFaceSet, "IndexedFaceSet");
}

SoBrepFaceSet::SoBrepFaceSet()
{
    SO_NODE_CONSTRUCTOR(SoBrepFaceSet);
    SO_NODE_ADD_FIELD(partIndex, (-1));

    selContext = std::make_shared<SelContext>();
    selContext2 = std::make_shared<SelContext>();
    packedColor = 0;

    pimpl = std::make_unique<VBO>();
}

SoBrepFaceSet::~SoBrepFaceSet() = default;

void SoBrepFaceSet::doAction(SoAction* action)
{
    if (action->getTypeId() == Gui::SoHighlightElementAction::getClassTypeId()) {
        Gui::SoHighlightElementAction* hlaction = static_cast<Gui::SoHighlightElementAction*>(action);
        selCounter.checkAction(hlaction);
        if (!hlaction->isHighlighted()) {
            SelContextPtr ctx
                = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext, false);
            if (ctx) {
                ctx->highlightIndex = -1;
                touch();
            }
            if (viewProvider) {
                viewProvider->setFaceHighlightActive(false);
            }
            return;
        }

        const SoDetail* detail = hlaction->getElement();
        if (!detail) {
            SelContextPtr ctx = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext);
            ctx->highlightIndex = std::numeric_limits<int>::max();
            ctx->highlightColor = hlaction->getColor();
            touch();
        }
        else {
            if (!detail->isOfType(SoFaceDetail::getClassTypeId())) {
                SelContextPtr ctx
                    = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext, false);
                if (ctx) {
                    ctx->highlightIndex = -1;
                    touch();
                }
                if (viewProvider) {
                    viewProvider->setFaceHighlightActive(false);
                }
            }
            else {
                int index = static_cast<const SoFaceDetail*>(detail)->getPartIndex();
                SelContextPtr ctx = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext);
                ctx->highlightIndex = index;
                ctx->highlightColor = hlaction->getColor();
                touch();
            }
        }
        return;
    }
    else if (action->getTypeId() == Gui::SoSelectionElementAction::getClassTypeId()) {
        Gui::SoSelectionElementAction* selaction = static_cast<Gui::SoSelectionElementAction*>(action);
        switch (selaction->getType()) {
            case Gui::SoSelectionElementAction::All: {
                SelContextPtr ctx
                    = Gui::SoFCSelectionRoot::getActionContext<SelContext>(action, this, selContext);
                selCounter.checkAction(selaction, ctx);
                ctx->selectionColor = selaction->getColor();
                ctx->selectionIndex.clear();
                ctx->selectionIndex.insert(-1);
                touch();
                return;
            }
            case Gui::SoSelectionElementAction::None:
                if (selaction->isSecondary()) {
                    if (Gui::SoFCSelectionRoot::removeActionContext(action, this)) {
                        touch();
                    }
                }
                else {
                    SelContextPtr ctx
                        = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext, false);
                    if (ctx) {
                        ctx->selectionIndex.clear();
                        ctx->colors.clear();
                        touch();
                    }
                }
                return;
            case Gui::SoSelectionElementAction::Color:
                if (selaction->isSecondary()) {
                    // FoamCAD BUG-4540: a face set shared by many links is coloured once per link; each
                    // touch notifies every instance (about 0.75 ms on the 2000-body assembly), so a batch
                    // owner may collect the touches and make one per node
                    auto touchOrDefer = [this] {
                        if (auto* nodes = Gui::SoSelectionElementAction::deferredTouches()) {
                            if (nodes->insert(this).second) {
                                ref();
                            }
                        }
                        else {
                            touch();
                        }
                    };
                    const auto& colors = selaction->getColors();
                    auto ctx
                        = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext, false);
                    if (colors.empty()) {
                        if (ctx) {
                            ctx->colors.clear();
                            if (ctx->isSelectAll()) {
                                Gui::SoFCSelectionRoot::removeActionContext(action, this);
                            }
                            touchOrDefer();
                        }
                        return;
                    }
                    static std::string element("Face");
                    if (colors.begin()->first.empty() || colors.lower_bound(element) != colors.end()) {
                        if (!ctx) {
                            ctx = Gui::SoFCSelectionRoot::getActionContext<SelContext>(action, this);
                            selCounter.checkAction(selaction, ctx);
                            ctx->selectAll();
                        }
                        if (ctx->setColors(selaction->getColors(), element)) {
                            touchOrDefer();
                        }
                    }
                }
                return;
            case Gui::SoSelectionElementAction::Remove:
            case Gui::SoSelectionElementAction::Append: {
                const SoDetail* detail = selaction->getElement();
                if (!detail || !detail->isOfType(SoFaceDetail::getClassTypeId())) {
                    if (selaction->isSecondary()) {
                        // For secondary context, a detail of different type means
                        // the user may want to partial render only other type of
                        // geometry. So we call below to obtain a action context.
                        // If no secondary context exist, it will create an empty
                        // one, and an empty secondary context inhibites drawing
                        // here.
                        auto ctx = Gui::SoFCSelectionRoot::getActionContext<SelContext>(action, this);
                        selCounter.checkAction(selaction, ctx);
                        touch();
                    }
                    return;
                }
                int index = static_cast<const SoFaceDetail*>(detail)->getPartIndex();
                if (selaction->getType() == Gui::SoSelectionElementAction::Append) {
                    auto ctx = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext);
                    selCounter.checkAction(selaction, ctx);
                    ctx->selectionColor = selaction->getColor();
                    if (ctx->isSelectAll()) {
                        ctx->selectionIndex.clear();
                    }
                    if (ctx->selectionIndex.insert(index).second) {
                        touch();
                    }
                }
                else {
                    auto ctx
                        = Gui::SoFCSelectionRoot::getActionContext(action, this, selContext, false);
                    if (ctx && ctx->removeIndex(index)) {
                        touch();
                    }
                }
                break;
            }
            default:
                break;
        }
        return;
    }
    else if (action->getTypeId() == Gui::SoVRMLAction::getClassTypeId()) {
        // update the materialIndex field to match with the number of triangles if needed
        SoState* state = action->getState();
        Binding mbind = this->findMaterialBinding(state);
        if (mbind == PER_PART) {
            const SoLazyElement* mat = SoLazyElement::getInstance(state);
            int numColor = 1;
            int numParts = partIndex.getNum();
            if (mat) {
                numColor = mat->getNumDiffuse();
                if (numColor == numParts) {
                    int count = 0;
                    const int32_t* indices = this->partIndex.getValues(0);
                    for (int i = 0; i < numParts; i++) {
                        count += indices[i];
                    }
                    this->materialIndex.setNum(count);
                    int32_t* matind = this->materialIndex.startEditing();
                    int32_t k = 0;
                    for (int i = 0; i < numParts; i++) {
                        for (int j = 0; j < indices[i]; j++) {
                            matind[k++] = i;
                        }
                    }
                    this->materialIndex.finishEditing();
                }
            }
        }
    }
    // The recommended way to set 'updateVbo' is to reimplement the method 'notify'
    // but the base class made this method private so that we can't override it.
    // So, the alternative way is to write a custom SoAction class.
    else if (action->getTypeId() == Gui::SoUpdateVBOAction::getClassTypeId()) {
        for (auto& v : PRIVATE(this)->vbomap) {
            v.second.updateVbo = true;
            v.second.vboLoaded = false;
            v.second.building = false;  // BUG-4500: a sliced build restarts from the new data
        }
    }

    inherited::doAction(action);
}

#ifdef RENDER_GLARRAYS
void SoBrepFaceSet::GLRender(SoGLRenderAction* action)
{
    SoState* state = action->getState();
    // Disable caching for this node
    SoGLCacheContextElement::shouldAutoCache(state, SoGLCacheContextElement::DONT_AUTO_CACHE);

    SoMaterialBundle mb(action);
    Binding mbind = this->findMaterialBinding(state);

    SoTextureCoordinateBundle tb(action, true, false);
    SbBool doTextures = tb.needCoordinates();

    if (ctx->coordIndex.getNum() < 3) {
        return;
    }

    SelContextPtr ctx2;
    SelContextPtr ctx = Gui::SoFCSelectionRoot::getRenderContext<SelContext>(this, selContext, ctx2);
    if (ctx2 && ctx2->selectionIndex.empty()) {
        return;
    }

    int32_t hl_idx = ctx ? ctx->highlightIndex : -1;
    int32_t num_selected = ctx ? ctx->selectionIndex.size() : 0;

    renderHighlight(action, ctx);
    if (ctx && ctx->selectionIndex.size()) {
        if (ctx->isSelectAll()) {
            if (ctx2 && ctx2->selectionIndex.size()) {
                ctx2->selectionColor = ctx->selectionColor;
                renderSelection(action, ctx2);
            }
            else {
                renderSelection(action, ctx);
            }
            return;
        }
        renderSelection(action, ctx);
    }
    if (ctx2 && ctx2->selectionIndex.size()) {
        renderSelection(action, ctx2, false);
    }
    else {

        // When setting transparency shouldGLRender() handles the rendering and returns false.
        // Therefore generatePrimitives() needs to be re-implemented to handle the materials
        // correctly.
        if (!this->shouldGLRender(action)) {
            return;
        }

# ifdef RENDER_GLARRAYS
        if (!doTextures && index_array.size() && hl_idx < 0 && num_selected <= 0) {
            if (mbind == 0) {
                mb.sendFirst();  // only one material -> apply it!
                renderSimpleArray();
                return;
            }
            else if (mbind == 1) {
                renderColoredArray(&mb);
                return;
            }
        }
# endif

        Binding nbind = this->findNormalBinding(state);

        const SoCoordinateElement* coords;
        const SbVec3f* normals;
        const int32_t* cindices;
        int numindices;
        const int32_t* nindices;
        const int32_t* tindices;
        const int32_t* mindices;
        const int32_t* pindices;
        int numparts;
        SbBool normalCacheUsed;

        SbBool sendNormals = !mb.isColorOnly() || tb.isFunction();

        this->getVertexData(
            state,
            coords,
            normals,
            cindices,
            nindices,
            tindices,
            mindices,
            numindices,
            sendNormals,
            normalCacheUsed
        );

        mb.sendFirst();  // make sure we have the correct material

        // just in case someone forgot
        if (!mindices) {
            mindices = cindices;
        }
        if (!nindices) {
            nindices = cindices;
        }
        pindices = this->partIndex.getValues(0);
        numparts = this->partIndex.getNum();

        renderShape(
            state,
            vboAvailable,
            static_cast<const SoGLCoordinateElement*>(coords),
            cindices,
            numindices,
            pindices,
            numparts,
            normals,
            nindices,
            &mb,
            mindices,
            &tb,
            tindices,
            nbind,
            mbind,
            doTextures ? 1 : 0
        );

        if (normalCacheUsed) {
            this->readUnlockNormalCache();
        }
    }
    renderHighlight(action, ctx);
    renderSelection(action, ctx);
}

//****************************************************************************
// renderSimpleArray: normal and coord from vertex_array;
// no texture, color, highlight or selection but highet possible speed;
// all vertices written in one go!
//
void SoBrepFaceSet::renderSimpleArray()
{
    int cnt = index_array.size();
    if (cnt == 0) {
        return;
    }

    glEnableClientState(GL_NORMAL_ARRAY);
    glEnableClientState(GL_VERTEX_ARRAY);

    glInterleavedArrays(GL_N3F_V3F, 0, &(vertex_array[0]));
    glDrawElements(GL_TRIANGLES, cnt, GL_UNSIGNED_INT, &(index_array[0]));

    glDisableClientState(GL_VERTEX_ARRAY);
    glDisableClientState(GL_NORMAL_ARRAY);
}

//****************************************************************************
// renderColoredArray: normal and coord from vertex_array;
// no texture, highlight or selection but color / material array.
// needs to iterate over parts (i.e. geometry faces)
//
void SoBrepFaceSet::renderColoredArray(SoMaterialBundle* const materials)
{
    int num_parts = partIndex.getNum();
    int cnt = index_array.size();
    if (cnt == 0) {
        return;
    }

    glEnableClientState(GL_NORMAL_ARRAY);
    glEnableClientState(GL_VERTEX_ARRAY);

    glInterleavedArrays(GL_N3F_V3F, 0, &(vertex_array[0]));
    const int32_t* ptr = &(index_array[0]);

    for (int part_id = 0; part_id < num_parts; part_id++) {
        int tris = partIndex[part_id];

        if (tris > 0) {
            materials->send(part_id, true);
            glDrawElements(GL_TRIANGLES, 3 * tris, GL_UNSIGNED_INT, ptr);
            ptr += 3 * tris;
        }
    }

    glDisableClientState(GL_VERTEX_ARRAY);
    glDisableClientState(GL_NORMAL_ARRAY);
}
#else

void SoBrepFaceSet::GLRender(SoGLRenderAction* action)
{
    ZoneScoped;

    // SoBase::staticDataLock();
    static bool init = false;
    if (!init) {
        std::string ext = (const char*)(glGetString(GL_EXTENSIONS));
        PRIVATE(this)->vboAvailable = (ext.find("GL_ARB_vertex_buffer_object") != std::string::npos);
        init = true;
    }
    // SoBase::staticDataUnlock();

    if (this->coordIndex.getNum() < 3) {
        return;
    }

    // FoamCAD M7 D-B065-4: Hidden Line (SoRenderManager::HIDDEN_LINE and the image capture in
    // View3DInventorViewer) draws the scene a second time under a LINES draw-style override, so the
    // faces drew the triangles of their display mesh as diagonal lines. The edges come from
    // SoBrepEdgeSet; a face set adds nothing to that pass (its depth came from the first one).
    if (SoOverrideElement::getDrawStyleOverride(action->getState())
        && SoDrawStyleElement::get(action->getState()) == SoDrawStyleElement::LINES) {
        return;
    }

    SelContextPtr ctx2;
    std::vector<SelContextPtr> ctxs;
    SelContextPtr ctx = Gui::SoFCSelectionRoot::getRenderContext(this, selContext, ctx2);
    if (ctx2 && ctx2->selectionIndex.empty()) {
        return;
    }
    if (selContext2->checkGlobal(ctx)) {
        ctx = selContext2;
    }
    if (ctx && (ctx->selectionIndex.empty() && ctx->highlightIndex < 0)) {
        ctx.reset();
    }

    auto state = action->getState();
    selCounter.checkRenderCache(state);

    bool hasContextHighlight = ctx && ctx->isHighlighted() && !ctx->isHighlightAll()
        && ctx->highlightIndex >= 0 && ctx->highlightIndex < partIndex.getNum();

    // for the tool add this node to delayed paths as we want to render it on top of the scene
    if (Gui::Selection().isClarifySelectionActive() && hasContextHighlight) {

        if (!Gui::SoDelayedAnnotationsElement::isProcessingDelayedPaths) {
            if (viewProvider) {
                viewProvider->setFaceHighlightActive(true);
            }

            const SoPath* currentPath = action->getCurPath();
            Gui::SoDelayedAnnotationsElement::addDelayedPath(action->getState(), currentPath->copy(), 100);
            return;
        }
        else {
            // during priority delayed paths processing:
            // render base faces normally first, then render highlight on top

            inherited::GLRender(action);

            state->push();
            glEnable(GL_BLEND);
            glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
            glDepthMask(false);
            glDisable(GL_DEPTH_TEST);

            renderHighlight(action, ctx);

            state->pop();
            return;
        }
    }

    // override material binding to PER_PART_INDEX to achieve
    // preselection/selection with transparency
    bool pushed = overrideMaterialBinding(action, ctx, ctx2);
    if (!pushed) {
        // for non transparent cases, we still use the old selection rendering
        // code, because it can override emission color, which gives a more
        // distinguishable selection highlight. The above material binding
        // override method can't, because Coin does not support per part
        // emission color

        // There are a few factors affects the rendering order.
        //
        // 1) For normal case, the highlight (preselection) is the top layer. And since
        // the depth buffer clipping is on here, we shall draw highlight first, then
        // selection, then the rest part.
        //
        // 2) If action->isRenderingDelayedPaths() is true, it means we are rendering
        // with depth buffer clipping turned off (always on top rendering), so we shall
        // draw the top layer last, i.e. renderHighlight() last
        //
        // 3) If highlightIndex==INT_MAX, it means we are rendering full object highlight
        // In order to not obscure selection layer, we shall draw highlight after selection
        // if and only if it is not a full object selection.
        //
        // Transparency complicates stuff even more, but not here. It will be handled inside
        // overrideMaterialBinding()
        //
        if (ctx && ctx->highlightIndex == std::numeric_limits<int>::max()) {
            if (ctx->selectionIndex.empty() || ctx->isSelectAll()) {
                if (ctx2) {
                    ctx2->selectionColor = ctx->highlightColor;
                    renderSelection(action, ctx2);
                }
                else {
                    renderHighlight(action, ctx);
                }
            }
            else {
                if (!action->isRenderingDelayedPaths()) {
                    renderSelection(action, ctx);
                }
                if (ctx2) {
                    ctx2->selectionColor = ctx->highlightColor;
                    renderSelection(action, ctx2);
                }
                else {
                    renderHighlight(action, ctx);
                }
                if (action->isRenderingDelayedPaths()) {
                    renderSelection(action, ctx);
                }
            }
            return;
        }

        if (!action->isRenderingDelayedPaths()) {
            renderHighlight(action, ctx);
        }
        if (ctx && !ctx->selectionIndex.empty()) {
            if (ctx->isSelectAll()) {
                if (ctx2) {
                    ctx2->selectionColor = ctx->selectionColor;
                    renderSelection(action, ctx2);
                }
                else {
                    renderSelection(action, ctx);
                }
                if (action->isRenderingDelayedPaths()) {
                    renderHighlight(action, ctx);
                }
                return;
            }
            if (!action->isRenderingDelayedPaths()) {
                renderSelection(action, ctx);
            }
        }
        if (ctx2) {
            renderSelection(action, ctx2, false);
            if (action->isRenderingDelayedPaths()) {
                renderSelection(action, ctx);
                renderHighlight(action, ctx);
            }
            return;
        }
    }

    SoMaterialBundle mb(action);
    // It is important to send material before shouldGLRender(), otherwise
    // material override with transparncy won't work.
    mb.sendFirst();

    // FoamCAD BUG-1291: a shape with some transparent and some opaque parts is drawn by Coin as one blended
    // object without depth writes, so its back faces show through its opaque front faces. Draw the opaque
    // parts here, with depth writes; the blended pass then depth-tests against them.
    renderOpaqueParts(action, &mb);

    // When setting transparency shouldGLRender() handles the rendering and returns false.
    // Therefore generatePrimitives() needs to be re-implemented to handle the materials
    // correctly.
    // FoamCAD BUG-4471: while the view moves, renderMoving may draw the coarser mesh instead.
    if (this->shouldGLRender(action) && !renderMoving(action, &mb, ctx || ctx2)) {
        Binding mbind = this->findMaterialBinding(state);
        Binding nbind = this->findNormalBinding(state);

        const SoCoordinateElement* coords;
        const SbVec3f* normals;
        const int32_t* cindices;
        int numindices;
        const int32_t* nindices;
        const int32_t* tindices;
        const int32_t* mindices;
        const int32_t* pindices;
        int numparts;
        SbBool doTextures;
        SbBool normalCacheUsed;

        SoTextureCoordinateBundle tb(action, true, false);
        doTextures = tb.needCoordinates();
        SbBool sendNormals = !mb.isColorOnly() || tb.isFunction();

        this->getVertexData(
            state,
            coords,
            normals,
            cindices,
            nindices,
            tindices,
            mindices,
            numindices,
            sendNormals,
            normalCacheUsed
        );

        // just in case someone forgot
        if (!mindices) {
            mindices = cindices;
        }
        if (!nindices) {
            nindices = cindices;
        }
        pindices = this->partIndex.getValues(0);
        numparts = this->partIndex.getNum();

        SbBool hasVBO = !ctx2 && PRIVATE(this)->vboAvailable;
        if (hasVBO) {
            // get the VBO status of the viewer
            Gui::SoGLVBOActivatedElement::get(state, hasVBO);
        }
        renderShape(
            action,
            hasVBO,
            static_cast<const SoGLCoordinateElement*>(coords),
            cindices,
            numindices,
            pindices,
            numparts,
            normals,
            nindices,
            &mb,
            mindices,
            &tb,
            tindices,
            nbind,
            mbind,
            doTextures ? 1 : 0
        );

        if (normalCacheUsed) {
            this->readUnlockNormalCache();
        }
    }

    if (pushed) {
        state->pop();
    }
    else if (action->isRenderingDelayedPaths()) {
        renderSelection(action, ctx);
        renderHighlight(action, ctx);
    }
}
#endif

bool SoBrepFaceSet::overrideMaterialBinding(SoGLRenderAction* action, SelContextPtr ctx, SelContextPtr ctx2)
{
    if (!ctx && !ctx2) {
        return false;
    }

    auto state = action->getState();
    auto mb = SoMaterialBindingElement::get(state);

    auto element = SoLazyElement::getInstance(state);
    const SbColor* diffuse = element->getDiffusePointer();
    if (!diffuse) {
        return false;
    }
    int diffuse_size = element->getNumDiffuse();

    const float* trans = element->getTransparencyPointer();
    int trans_size = element->getNumTransparencies();
    if (!trans || !trans_size) {
        return false;
    }
    float trans0 = 0.0;
    bool hasTransparency = false;
    for (int i = 0; i < trans_size; ++i) {
        if (trans[i] != 0.0) {
            hasTransparency = true;
            trans0 = trans[i];
            break;
        }
    }

    // Override material binding to PER_PART_INDEXED so that we can reuse coin
    // rendering for both selection, preselection and partial rendering. The
    // main purpose is such that selection and preselection can have correct
    // transparency, too.
    //
    // Criteria of using material binding override:
    // 1) original material binding is either overall or per_part. We can
    //    support others, but omitted here to simplify coding logic, and
    //    because it seems FC only uses these two.
    // 2) either of the following :
    //      a) has highlight or selection and Selection().needPickPoint, so that
    //         any preselected/selected part automatically become transparent
    //      b) has transparency
    //      c) has color override in secondary context

    if ((mb == SoMaterialBindingElement::OVERALL
         || (mb == SoMaterialBindingElement::PER_PART && diffuse_size >= partIndex.getNum()))
        && (trans0 != 0.0 || (ctx2 && !ctx2->colors.empty()))) {
        state->push();

        packedColors.clear();

        if (ctx2) {
            ctx2->trans0 = 0.0;
        }

        uint32_t diffuseColor = diffuse[0].getPackedValue(trans0);
        int singleColor = 0;
        if (ctx && ctx->isHighlightAll()) {
            singleColor = 1;
            diffuseColor = ctx->highlightColor.getPackedValue(trans0);
        }
        else if (ctx && ctx->isSelectAll()) {
            diffuseColor = ctx->selectionColor.getPackedValue(trans0);
            singleColor = ctx->isHighlighted() ? -1 : 1;
        }
        else if (ctx2 && ctx2->isSingleColor(diffuseColor, hasTransparency)) {
            singleColor = ctx ? -1 : 1;
        }

        bool partialRender = (ctx2 && !ctx2->isSelectAll());

        if (singleColor > 0 && !partialRender) {
            // optimization for single color non-partial rendering
            SoMaterialBindingElement::set(state, SoMaterialBindingElement::OVERALL);
            SoOverrideElement::setMaterialBindingOverride(state, this, true);
            packedColors.push_back(diffuseColor);
            SoLazyElement::setPacked(state, this, 1, packedColors.data(), hasTransparency);
            SoTextureEnabledElement::set(state, this, false);

            if (hasTransparency && action->isRenderingDelayedPaths()) {
                // rendering delayed paths means we are doing annotation (e.g.
                // always on top rendering). To render transparency correctly in
                // this case, we shall use openGL transparency blend. Override
                // using SoLazyElement::setTransparencyType() doesn't seem to work
                glEnable(GL_BLEND);
                glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
                glDepthMask(false);
            }
            return true;
        }

        matIndex.clear();
        matIndex.reserve(partIndex.getNum());

        if (ctx && (ctx->isSelectAll() || ctx->isHighlightAll())) {
            matIndex.resize(partIndex.getNum(), 0);
            if (!partialRender) {
                packedColors.push_back(diffuseColor);
            }
            else {
                // default to full transparent
                packedColors.push_back(SbColor(1.0, 1.0, 1.0).getPackedValue(1.0));
                packedColors.push_back(diffuseColor);
                for (auto idx : ctx2->selectionIndex) {
                    if (idx >= 0 && idx < partIndex.getNum()) {
                        matIndex[idx] = packedColors.size() - 1;  // show only the selected
                    }
                }
            }
            if (ctx->highlightIndex >= 0 && ctx->highlightIndex < partIndex.getNum()) {
                packedColors.push_back(ctx->highlightColor.getPackedValue(trans0));
                matIndex[ctx->highlightIndex] = packedColors.size() - 1;
            }
        }
        else {
            if (partialRender) {
                packedColors.push_back(SbColor(1.0, 1.0, 1.0).getPackedValue(1.0));
                matIndex.resize(partIndex.getNum(), 0);

                if (mb == SoMaterialBindingElement::OVERALL || singleColor) {
                    packedColors.push_back(diffuseColor);
                    auto cidx = packedColors.size() - 1;
                    for (auto idx : ctx2->selectionIndex) {
                        if (idx >= 0 && idx < partIndex.getNum()) {
                            if (!singleColor && ctx2->applyColor(idx, packedColors, hasTransparency)) {
                                matIndex[idx] = packedColors.size() - 1;
                            }
                            else {
                                matIndex[idx] = cidx;
                            }
                        }
                    }
                }
                else {
                    assert(diffuse_size >= partIndex.getNum());
                    for (auto idx : ctx2->selectionIndex) {
                        if (idx >= 0 && idx < partIndex.getNum()) {
                            if (!ctx2->applyColor(idx, packedColors, hasTransparency)) {
                                auto t = idx < trans_size ? trans[idx] : trans0;
                                packedColors.push_back(diffuse[idx].getPackedValue(t));
                            }
                            matIndex[idx] = packedColors.size() - 1;
                        }
                    }
                }
            }
            else if (mb == SoMaterialBindingElement::OVERALL || singleColor) {
                packedColors.push_back(diffuseColor);
                matIndex.resize(partIndex.getNum(), 0);

                if (ctx2 && !singleColor) {
                    for (auto& v : ctx2->colors) {
                        int idx = v.first;
                        if (idx >= 0 && idx < partIndex.getNum()) {
                            packedColors.push_back(ctx2->packColor(v.second, hasTransparency));
                            matIndex[idx] = packedColors.size() - 1;
                        }
                    }
                }
            }
            else {
                assert(diffuse_size >= partIndex.getNum());
                packedColors.reserve(diffuse_size + 3);
                for (int i = 0; i < diffuse_size; ++i) {
                    auto t = i < trans_size ? trans[i] : trans0;
                    matIndex.push_back(i);
                    if (!ctx2 || !ctx2->applyColor(i, packedColors, hasTransparency)) {
                        packedColors.push_back(diffuse[i].getPackedValue(t));
                    }
                }
            }

            if (ctx && !ctx->selectionIndex.empty()) {
                packedColors.push_back(ctx->selectionColor.getPackedValue(trans0));
                for (auto idx : ctx->selectionIndex) {
                    if (idx >= 0 && idx < partIndex.getNum()) {
                        matIndex[idx] = packedColors.size() - 1;
                    }
                }
            }
            if (ctx && ctx->highlightIndex >= 0 && ctx->highlightIndex < partIndex.getNum()) {
                packedColors.push_back(ctx->highlightColor.getPackedValue(trans0));
                matIndex[ctx->highlightIndex] = packedColors.size() - 1;
            }
        }

        size_t num = materialIndex.getNum();
        if (num != matIndex.size() || materialIndex.getValues(0) != matIndex.data()) {
            SbBool notify = enableNotify(FALSE);
            materialIndex.setValuesPointer(matIndex.size(), matIndex.data());
            if (notify) {
                enableNotify(notify);
            }
        }

        SoMaterialBindingElement::set(state, this, SoMaterialBindingElement::PER_PART_INDEXED);
        SoLazyElement::setPacked(state, this, packedColors.size(), packedColors.data(), hasTransparency);
        SoTextureEnabledElement::set(state, this, false);

        if (hasTransparency && action->isRenderingDelayedPaths()) {
            // rendering delayed paths means we are doing annotation (e.g.
            // always on top rendering). To render transparency correctly in
            // this case, we shall use openGL transparency blend. Override
            // using SoLazyElement::setTransparencyType() doesn't seem to work
            glEnable(GL_BLEND);
            glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
            glDepthMask(false);
        }
        return true;
    }
    return false;
}

bool SoBrepFaceSet::renderOpaqueParts(SoGLRenderAction* action, SoMaterialBundle* mb)
{
    if (action->isRenderingTranspPaths() || action->isRenderingDelayedPaths()) {
        return false;
    }
    SoState* state = action->getState();
    const SoLazyElement* lazy = SoLazyElement::getInstance(state);
    if (!lazy->isTransparent()) {
        return false;
    }
    const int numparts = this->partIndex.getNum();
    const int32_t* pindices = this->partIndex.getValues(0);
    Binding mbind = this->findMaterialBinding(state);
    if (numparts < 2 || !pindices || (mbind != PER_PART && mbind != PER_PART_INDEXED)) {
        return false;
    }

    const SoCoordinateElement* coords;
    const SbVec3f* normals;
    const int32_t* cindices;
    int numindices;
    const int32_t* nindices;
    const int32_t* tindices;
    const int32_t* mindices;
    SbBool normalCacheUsed;
    Binding nbind = this->findNormalBinding(state);
    SoTextureCoordinateBundle tb(action, true, false);
    if (tb.needCoordinates()) {
        return false;
    }
    SbBool sendNormals = !mb->isColorOnly() || tb.isFunction();
    this->getVertexData(
        state, coords, normals, cindices, nindices, tindices, mindices, numindices, sendNormals, normalCacheUsed
    );
    if (!mindices) {
        mindices = cindices;
    }
    if (!nindices) {
        nindices = cindices;
    }

    auto isOpaque = [&](int m) {
        if (m < 0) {
            m = 0;
        }
        if (lazy->isPacked()) {
            const uint32_t* packed = lazy->getPackedPointer();
            int n = lazy->getNumDiffuse();
            return !packed || n <= 0 || (packed[std::min(m, n - 1)] & 0xff) == 0xff;
        }
        const float* t = lazy->getTransparencyPointer();
        int n = lazy->getNumTransparencies();
        return !t || n <= 0 || t[std::min(m, n - 1)] == 0.0F;
    };

    long total = 0;
    for (int p = 0; p < numparts; ++p) {
        total += pindices[p];
    }
    bool done = false;
    // every triangle is four indices (three vertices and the -1 separator)
    if (cindices && total * 4 == numindices) {
        std::vector<int32_t> vi;
        std::vector<int32_t> ni;
        std::vector<int32_t> pi;
        std::vector<int32_t> mi;
        std::vector<SbVec3f> nv;
        bool anyTransparent = false;
        long tri = 0;
        for (int p = 0; p < numparts; ++p) {
            const int count = pindices[p];
            int m = (mbind == PER_PART) ? p : mindices[p];
            if (!isOpaque(m)) {
                anyTransparent = true;
            }
            else if (count > 0) {
                vi.insert(vi.end(), cindices + tri * 4, cindices + (tri + count) * 4);
                if (nbind == PER_VERTEX_INDEXED || nbind == PER_FACE_INDEXED) {
                    ni.insert(ni.end(), nindices + tri * 4, nindices + (tri + count) * 4);
                }
                else if (normals && nbind == PER_VERTEX) {
                    nv.insert(nv.end(), normals + tri * 3, normals + (tri + count) * 3);
                }
                else if (normals && nbind == PER_FACE) {
                    nv.insert(nv.end(), normals + tri, normals + tri + count);
                }
                pi.push_back(count);
                mi.push_back(m);
            }
            tri += count;
        }
        if (anyTransparent && !pi.empty()) {
            const bool sequential = (nbind == PER_VERTEX || nbind == PER_FACE);
            renderShape(
                action,
                false,
                static_cast<const SoGLCoordinateElement*>(coords),
                vi.data(),
                static_cast<int>(vi.size()),
                pi.data(),
                static_cast<int>(pi.size()),
                sequential ? nv.data() : normals,
                ni.empty() ? vi.data() : ni.data(),
                mb,
                mi.data(),
                &tb,
                nullptr,
                nbind,
                PER_PART_INDEXED,
                0
            );
            done = true;
        }
    }
    if (normalCacheUsed) {
        this->readUnlockNormalCache();
    }
    return done;
}

namespace
{
unsigned long long movingDrawCount = 0;  // GUI thread only
}

void SoBrepFaceSet::setMovingMesh(std::shared_ptr<const Part::DisplayMesh> mesh, bool expected)
{
    movingMesh = std::move(mesh);
    movingExpected = expected || movingMesh;
    movingForIndices = this->coordIndex.getNum();
}

unsigned long long SoBrepFaceSet::movingDraws()
{
    return movingDrawCount;
}

bool SoBrepFaceSet::renderMoving(SoGLRenderAction* action, SoMaterialBundle* mb, bool selectionContext)
{
    if (!movingExpected) {
        return false;
    }
    SoState* state = action->getState();
    // Read in both modes: the caches above then depend on the mode (SoFCInteractiveElement::matches), so the cache
    // built at rest keeps the full mesh and the one built while moving the coarser one.
    if (!Gui::SoFCInteractiveElement::get(state)) {
        return false;
    }
    const Part::DisplayMesh* mesh = movingMesh.get();
    if (!mesh) {
        // still being built: keep these moving frames out of the caches, so the cache made while moving holds the
        // coarser mesh once it is there
        SoCacheElement::invalidate(state);
        return false;
    }
    // Only the plain opaque draw: selection or highlight on this shape, transparency, on-top paths, textures and
    // VBO rendering keep the full mesh. The arrays must still be the ones the moving mesh was made for.
    if (selectionContext || action->isRenderingDelayedPaths() || action->isRenderingTranspPaths()
        || SoLazyElement::getInstance(state)->isTransparent()
        || this->coordIndex.getNum() != movingForIndices
        || static_cast<size_t>(this->partIndex.getNum()) != mesh->partIndex.size()) {
        return false;
    }
    const Binding mbind = this->findMaterialBinding(state);
    if (mbind != OVERALL && mbind != PER_PART) {
        return false;
    }
    // BUG-4500: a shape drawn from its complete vertex buffer keeps the full mesh; one still in immediate mode (small,
    // or its buffer still being built) may draw the moving mesh.
    SbBool vbo = PRIVATE(this)->vboAvailable;
    if (vbo) {
        Gui::SoGLVBOActivatedElement::get(state, vbo);
    }
    if (vbo && PRIVATE(this)->ready(action->getCacheContext(), this->coordIndex.getNum())) {
        return false;
    }
    SoTextureCoordinateBundle tb(action, true, false);
    if (tb.needCoordinates()) {
        return false;
    }

    const float* coords = mesh->coords.data();
    const float* normals = mesh->normals.data();
    const int32_t* index = mesh->faceIndex.data();
    const size_t numCoords = mesh->coords.size() / 3;
    const size_t numNormals = mesh->normals.size() / 3;
    const size_t numTriangles = mesh->faceIndex.size() / 4;
    size_t tri = 0;
    glBegin(GL_TRIANGLES);
    for (size_t part = 0; part < mesh->partIndex.size() && tri < numTriangles; ++part) {
        const int32_t count = mesh->partIndex[part];
        if (count > 0 && mbind == PER_PART) {
            mb->send(static_cast<int>(part), TRUE);
        }
        for (int32_t k = 0; k < count && tri < numTriangles; ++k, ++tri) {
            const int32_t* corners = index + 4 * tri;
            if (std::any_of(corners, corners + 3, [numCoords](int32_t node) {
                    return node < 0 || static_cast<size_t>(node) >= numCoords;
                })) {
                continue;
            }
            for (int corner = 0; corner < 3; ++corner) {
                const int32_t node = corners[corner];
                if (static_cast<size_t>(node) < numNormals) {
                    glNormal3fv(normals + 3 * node);
                }
                glVertex3fv(coords + 3 * node);
            }
        }
    }
    glEnd();
    ++movingDrawCount;
    return true;
}

namespace
{
bool faceArraysOn = true;              // GUI thread only (PartGui.setFaceArrays)
unsigned long long arrayDrawCount = 0;  // GUI thread only
}  // namespace

void SoBrepFaceSet::setFaceArrays(bool on)
{
    faceArraysOn = on;
}

bool SoBrepFaceSet::faceArrays()
{
    return faceArraysOn;
}

unsigned long long SoBrepFaceSet::arrayDraws()
{
    return arrayDrawCount;
}

// FoamCAD BUG-2226/4471: Plate900 (522k triangles) cost 38-71 ms of GUI CPU per frame in the per-corner loop of
// renderShape (two GL calls per corner; Coin does not cache shapes that large). This sends the same triangles,
// normals and materials in the same order as vertex arrays: one glDrawElements per face, with the arrays rebased on
// the face's lowest vertex so the driver reads only that face's vertices. It takes only the whole shape as the
// node holds it (not the selection/highlight subsets), materials OVERALL / PER_PART / PER_PART_INDEXED, normals
// indexed like the coordinates (or none), no buffer object bound; anything else keeps the per-corner loop.
bool SoBrepFaceSet::renderArrays(
    SoGLRenderAction* action,
    const SoGLCoordinateElement* vertexlist,
    const int32_t* vertexindices,
    int num_indices,
    const int32_t* partindices,
    int num_partindices,
    const SbVec3f* normals,
    const int32_t* normalindices,
    SoMaterialBundle* materials,
    const int32_t* matindices,
    int nbind,
    int mbind
)
{
    if (!faceArraysOn || vertexindices != this->coordIndex.getValues(0) || num_indices != this->coordIndex.getNum()
        || partindices != this->partIndex.getValues(0) || num_partindices != this->partIndex.getNum()) {
        return false;
    }
    if (mbind != OVERALL && mbind != PER_PART && mbind != PER_PART_INDEXED) {
        return false;
    }
    // the per-corner loop sends a normal per corner only for PER_VERTEX(_INDEXED) normals; OVERALL sends none
    const bool sendNormals = normals && nbind != OVERALL;
    if (sendNormals && (nbind != PER_VERTEX_INDEXED || normalindices != vertexindices)) {
        return false;
    }
    const int numverts = vertexlist->getNum();
    const SbVec3f* coords3d = vertexlist->getArrayPtr3();
    if (!coords3d || numverts <= 0) {
        return false;
    }

    if (arrayKey != this->getNodeId() || arrayVertexCount != numverts) {
        // the corners the per-corner loop draws: "v1 v2 v3 -1" per triangle (triangle t at 4 t), up to the first
        // invalid one. FoamCAD BUG-2226 (R30 G1a/G1c): built in place, two plain passes per face, with no
        // intermediate list: plate900's 522k triangles took ~12 ms in the first frame (lane H probe h16).
        arrayCorners.clear();
        arrayRuns.clear();
        arrayMaxVertex = -1;
        size_t numTriangles = 0;
        for (size_t at = 0; at + 2 < static_cast<size_t>(num_indices); at += 4, ++numTriangles) {
            const int32_t v1 = vertexindices[at], v2 = vertexindices[at + 1], v3 = vertexindices[at + 2];
            if (v1 < 0 || v2 < 0 || v3 < 0 || v1 >= numverts || v2 >= numverts || v3 >= numverts) {
                break;
            }
            arrayMaxVertex = std::max({arrayMaxVertex, v1, v2, v3});
        }
        arrayCorners.resize(3 * numTriangles);
        const auto addRun = [&](size_t firstTri, size_t tris, int32_t part) {
            int32_t base = std::numeric_limits<int32_t>::max();
            for (size_t t = firstTri; t < firstTri + tris; ++t) {
                const int32_t* c = vertexindices + 4 * t;
                base = std::min({base, c[0], c[1], c[2]});
            }
            uint32_t* out = arrayCorners.data() + 3 * firstTri;
            for (size_t t = firstTri; t < firstTri + tris; ++t) {
                const int32_t* c = vertexindices + 4 * t;
                *out++ = static_cast<uint32_t>(c[0] - base);
                *out++ = static_cast<uint32_t>(c[1] - base);
                *out++ = static_cast<uint32_t>(c[2] - base);
            }
            arrayRuns.push_back({static_cast<uint32_t>(3 * firstTri), static_cast<uint32_t>(3 * tris), base, part});
        };
        size_t tri = 0;
        int32_t part = 0;
        for (; part < num_partindices && tri < numTriangles; ++part) {
            const int32_t count = partindices[part];
            if (count == 0) {
                continue;  // a face with no triangles: its material is skipped
            }
            // a negative count never ends (the loop then draws everything left with this face's material)
            const size_t tris = count < 0 ? numTriangles - tri
                                          : std::min(static_cast<size_t>(count), numTriangles - tri);
            addRun(tri, tris, part);
            tri += tris;
            if (count < 0) {
                break;
            }
        }
        if (tri < numTriangles && (num_partindices == 0 || part >= num_partindices)) {
            // corners after the last face: the loop sends the next material slot once, then draws them
            addRun(tri, numTriangles - tri, part);
        }
        arrayKey = this->getNodeId();
        arrayVertexCount = numverts;
    }
    if (arrayRuns.empty()) {
        return false;
    }
    if (sendNormals) {
        // the normals must come from the normal node (not Coin's generated cache, indexed its own way) and cover
        // every vertex the corners use
        const SoNormalElement* element = SoNormalElement::getInstance(action->getState());
        if (!element || element->getArrayPtr() != normals || element->getNum() <= arrayMaxVertex) {
            return false;
        }
    }
    // client arrays need no buffer object bound (a pointer would be read as an offset into it)
    GLint arrayBuffer = 0;
    GLint elementBuffer = 0;
    glGetIntegerv(GL_ARRAY_BUFFER_BINDING, &arrayBuffer);
    glGetIntegerv(GL_ELEMENT_ARRAY_BUFFER_BINDING, &elementBuffer);
    if (arrayBuffer != 0 || elementBuffer != 0) {
        return false;
    }

    glPushClientAttrib(GL_CLIENT_VERTEX_ARRAY_BIT);
    glEnableClientState(GL_VERTEX_ARRAY);
    if (sendNormals) {
        glEnableClientState(GL_NORMAL_ARRAY);
    }
    for (const ArrayRun& run : arrayRuns) {
        if (mbind == PER_PART) {
            materials->send(run.part, true);
        }
        else if (mbind == PER_PART_INDEXED) {
            materials->send(matindices[run.part], true);
        }
        glVertexPointer(3, GL_FLOAT, 0, coords3d + run.base);
        if (sendNormals) {
            glNormalPointer(GL_FLOAT, 0, normals + run.base);
        }
        glDrawElements(GL_TRIANGLES, static_cast<GLsizei>(run.count), GL_UNSIGNED_INT, arrayCorners.data() + run.first);
    }
    glPopClientAttrib();
    if (sendNormals) {
        // the per-corner loop leaves the last corner's normal current; after an array draw it is undefined
        const ArrayRun& last = arrayRuns.back();
        glNormal3fv(reinterpret_cast<const GLfloat*>(normals + last.base + arrayCorners[last.first + last.count - 1]));
    }
    ++arrayDrawCount;
    return true;
}

void SoBrepFaceSet::GLRenderBelowPath(SoGLRenderAction* action)
{
    inherited::GLRenderBelowPath(action);
}

void SoBrepFaceSet::computeBBox(SoAction* action, SbBox3f& box, SbVec3f& center)
{
    // FoamCAD BUG-2226 (R30 G1a/G1c): SoIndexedShape::computeBBox took 15-23 ms per touched plate900 face set (lane H
    // probe h17), one out-of-line extendBy per corner. Same result in one inline pass: the box of every indexed
    // corner, and the centre as Coin makes it, the float sum in index order times 1/n (bit-equal on the pavilion and
    // plate900, probe h18). Anything else (vertexProperty, 2D/4D coordinates, an index past the coordinates) is left
    // to Coin.
    const SoCoordinateElement* coords = SoCoordinateElement::getInstance(action->getState());
    if (this->vertexProperty.getValue() || !coords->is3D()) {
        inherited::computeBBox(action, box, center);
        return;
    }
    const SbVec3f* points = coords->getArrayPtr3();
    const int32_t numcoords = coords->getNum();
    // FoamCAD BUG-2226 (R31): the same result, made with the mesh off the GUI thread, while nothing changed since
    if (presetFor != 0 && presetFor == this->getNodeId() && coords->getNodeId() == presetCoordsFor
        && numcoords == presetNumCoords) {
        center.setValue(presetSum[0], presetSum[1], presetSum[2]);
        if (presetCorners) {
            box.setBounds(presetBounds[0], presetBounds[1], presetBounds[2], presetBounds[3], presetBounds[4], presetBounds[5]);
            center /= float(presetCorners);
        }
        return;
    }
    const int32_t* ptr = this->coordIndex.getValues(0);
    const int32_t* end = ptr + this->coordIndex.getNum();
    float lo[3] = {0.0f, 0.0f, 0.0f};
    float hi[3] = {0.0f, 0.0f, 0.0f};
    float sum[3] = {0.0f, 0.0f, 0.0f};
    int numpts = 0;
    for (; ptr < end; ++ptr) {
        const int32_t idx = *ptr;
        if (idx < 0) {
            continue;
        }
        if (idx >= numcoords) {
            inherited::computeBBox(action, box, center);
            return;
        }
        const float* v = points[idx].getValue();
        if (numpts == 0) {
            for (int k = 0; k < 3; ++k) {
                lo[k] = hi[k] = v[k];
            }
        }
        for (int k = 0; k < 3; ++k) {
            lo[k] = std::min(lo[k], v[k]);
            hi[k] = std::max(hi[k], v[k]);
            sum[k] += v[k];
        }
        ++numpts;
    }
    center.setValue(sum[0], sum[1], sum[2]);
    if (numpts) {
        box.setBounds(lo[0], lo[1], lo[2], hi[0], hi[1], hi[2]);
        center /= float(numpts);
    }
}

void SoBrepFaceSet::presetBBox(const float bounds[6], const float sum[3], int32_t corners, const SoCoordinate3* coordinates)
{
    presetFor = this->getNodeId();
    presetCoordsFor = coordinates->getNodeId();
    presetNumCoords = coordinates->point.getNum();
    std::copy(bounds, bounds + 6, presetBounds);
    std::copy(sum, sum + 3, presetSum);
    presetCorners = corners;
}

void SoBrepFaceSet::getBoundingBox(SoGetBoundingBoxAction* action)
{

    if (this->coordIndex.getNum() < 3) {
        return;
    }

    SelContextPtr ctx2 = Gui::SoFCSelectionRoot::getSecondaryActionContext<SelContext>(action, this);
    if (!ctx2 || ctx2->isSelectAll()) {
        inherited::getBoundingBox(action);
        return;
    }

    if (ctx2->selectionIndex.empty()) {
        return;
    }

    auto state = action->getState();
    auto coords = SoCoordinateElement::getInstance(state);
    const SbVec3f* coords3d = static_cast<const SoGLCoordinateElement*>(coords)->getArrayPtr3();
    const int32_t* cindices = this->coordIndex.getValues(0);
    const int32_t* pindices = this->partIndex.getValues(0);
    int numparts = this->partIndex.getNum();

    SbBox3f bbox;
    for (auto id : ctx2->selectionIndex) {
        if (id < 0 || id >= numparts) {
            break;
        }
        // coords
        int length = 0;
        int start = 0;
        length = (int)pindices[id] * 4;
        for (int j = 0; j < id; j++) {
            start += (int)pindices[j];
        }
        start *= 4;

        auto viptr = &cindices[start];
        auto viendptr = viptr + length;
        while (viptr + 2 < viendptr) {
            bbox.extendBy(coords3d[*viptr++]);
            bbox.extendBy(coords3d[*viptr++]);
            bbox.extendBy(coords3d[*viptr++]);
            ++viptr;
        }
    }

    if (!bbox.isEmpty()) {
        action->extendBy(bbox);
    }
}

// this macro actually makes the code below more readable  :-)
#define DO_VERTEX(idx) \
    if (mbind == PER_VERTEX) { \
        pointDetail.setMaterialIndex(matnr); \
        vertex.setMaterialIndex(matnr++); \
    } \
    else if (mbind == PER_VERTEX_INDEXED) { \
        pointDetail.setMaterialIndex(*mindices); \
        vertex.setMaterialIndex(*mindices++); \
    } \
    if (nbind == PER_VERTEX) { \
        pointDetail.setNormalIndex(normnr); \
        currnormal = &normals[normnr++]; \
        vertex.setNormal(*currnormal); \
    } \
    else if (nbind == PER_VERTEX_INDEXED) { \
        pointDetail.setNormalIndex(*nindices); \
        currnormal = &normals[*nindices++]; \
        vertex.setNormal(*currnormal); \
    } \
    if (tb.isFunction()) { \
        vertex.setTextureCoords(tb.get(coords->get3(idx), *currnormal)); \
        if (tb.needIndices()) \
            pointDetail.setTextureCoordIndex(tindices ? *tindices++ : texidx++); \
    } \
    else if (tbind != NONE) { \
        pointDetail.setTextureCoordIndex(tindices ? *tindices : texidx); \
        vertex.setTextureCoords(tb.get(tindices ? *tindices++ : texidx++)); \
    } \
    vertex.setPoint(coords->get3(idx)); \
    pointDetail.setCoordinateIndex(idx); \
    this->shapeVertex(&vertex);

void SoBrepFaceSet::generatePrimitives(SoAction* action)
{
    // This is highly experimental!!!

    if (this->coordIndex.getNum() < 3) {
        return;
    }
    SoState* state = action->getState();

    if (this->vertexProperty.getValue()) {
        state->push();
        this->vertexProperty.getValue()->doAction(action);
    }

    Binding mbind = this->findMaterialBinding(state);
    Binding nbind = this->findNormalBinding(state);

    const SoCoordinateElement* coords;
    const SbVec3f* normals;
    const int32_t* cindices;
    int numindices;
    const int32_t* nindices;
    const int32_t* tindices;
    const int32_t* mindices;
    SbBool doTextures;
    SbBool sendNormals;
    SbBool normalCacheUsed;

    sendNormals = true;  // always generate normals

    this->getVertexData(
        state,
        coords,
        normals,
        cindices,
        nindices,
        tindices,
        mindices,
        numindices,
        sendNormals,
        normalCacheUsed
    );

    SoTextureCoordinateBundle tb(action, false, false);
    doTextures = tb.needCoordinates();

    if (!sendNormals) {
        nbind = OVERALL;
    }
    else if (normalCacheUsed && nbind == PER_VERTEX) {
        nbind = PER_VERTEX_INDEXED;
    }
    else if (normalCacheUsed && nbind == PER_FACE_INDEXED) {
        nbind = PER_FACE;
    }

    if (this->getNodeType() == SoNode::VRML1) {
        // For VRML1, PER_VERTEX means per vertex in shape, not PER_VERTEX
        // on the state.
        if (mbind == PER_VERTEX) {
            mbind = PER_VERTEX_INDEXED;
            mindices = cindices;
        }
        if (nbind == PER_VERTEX) {
            nbind = PER_VERTEX_INDEXED;
            nindices = cindices;
        }
    }

    Binding tbind = NONE;
    if (doTextures) {
        if (tb.isFunction() && !tb.needIndices()) {
            tbind = NONE;
            tindices = nullptr;
        }
        // FIXME: just call inherited::areTexCoordsIndexed() instead of
        // the if-check? 20020110 mortene.
        else if (SoTextureCoordinateBindingElement::get(state)
                 == SoTextureCoordinateBindingElement::PER_VERTEX) {
            tbind = PER_VERTEX;
            tindices = nullptr;
        }
        else {
            tbind = PER_VERTEX_INDEXED;
            if (!tindices) {
                tindices = cindices;
            }
        }
    }

    if (nbind == PER_VERTEX_INDEXED && !nindices) {
        nindices = cindices;
    }
    if (mbind == PER_VERTEX_INDEXED && !mindices) {
        mindices = cindices;
    }

    int texidx = 0;
    TriangleShape mode = POLYGON;
    TriangleShape newmode;
    const int32_t* viptr = cindices;
    const int32_t* viendptr = viptr + numindices;
    const int32_t* piptr = this->partIndex.getValues(0);
    int num_partindices = this->partIndex.getNum();
    const int32_t* piendptr = piptr + num_partindices;
    int32_t v1, v2, v3, v4, v5 = 0, pi;  // v5 init unnecessary, but kills a compiler warning.

    SoPrimitiveVertex vertex;
    SoPointDetail pointDetail;
    SoFaceDetail faceDetail;

    vertex.setDetail(&pointDetail);

    SbVec3f dummynormal(0, 0, 1);
    const SbVec3f* currnormal = &dummynormal;
    if (normals) {
        currnormal = normals;
    }
    vertex.setNormal(*currnormal);

    int matnr = 0;
    int normnr = 0;
    int trinr = 0;
    pi = piptr < piendptr ? *piptr++ : -1;
    while (pi == 0) {
        // It may happen that a part has no triangles
        pi = piptr < piendptr ? *piptr++ : -1;
        if (mbind == PER_PART) {
            matnr++;
        }
        else if (mbind == PER_PART_INDEXED) {
            mindices++;
        }
    }

    while (viptr + 2 < viendptr) {
        v1 = *viptr++;
        v2 = *viptr++;
        v3 = *viptr++;
        if (v1 < 0 || v2 < 0 || v3 < 0) {
            break;
        }
        v4 = viptr < viendptr ? *viptr++ : -1;
        if (v4 < 0) {
            newmode = TRIANGLES;
        }
        else {
            v5 = viptr < viendptr ? *viptr++ : -1;
            if (v5 < 0) {
                newmode = QUADS;
            }
            else {
                newmode = POLYGON;
            }
        }
        if (newmode != mode) {
            if (mode != POLYGON) {
                this->endShape();
            }
            mode = newmode;
            this->beginShape(action, mode, &faceDetail);
        }
        else if (mode == POLYGON) {
            this->beginShape(action, POLYGON, &faceDetail);
        }

        // vertex 1 can't use DO_VERTEX
        if (mbind == PER_PART) {
            if (trinr == 0) {
                pointDetail.setMaterialIndex(matnr);
                vertex.setMaterialIndex(matnr++);
            }
        }
        else if (mbind == PER_PART_INDEXED) {
            if (trinr == 0) {
                pointDetail.setMaterialIndex(*mindices);
                vertex.setMaterialIndex(*mindices++);
            }
        }
        else if (mbind == PER_VERTEX || mbind == PER_FACE) {
            pointDetail.setMaterialIndex(matnr);
            vertex.setMaterialIndex(matnr++);
        }
        else if (mbind == PER_VERTEX_INDEXED || mbind == PER_FACE_INDEXED) {
            pointDetail.setMaterialIndex(*mindices);
            vertex.setMaterialIndex(*mindices++);
        }
        if (nbind == PER_VERTEX || nbind == PER_FACE) {
            pointDetail.setNormalIndex(normnr);
            currnormal = &normals[normnr++];
            vertex.setNormal(*currnormal);
        }
        else if (nbind == PER_FACE_INDEXED || nbind == PER_VERTEX_INDEXED) {
            pointDetail.setNormalIndex(*nindices);
            currnormal = &normals[*nindices++];
            vertex.setNormal(*currnormal);
        }

        if (tb.isFunction()) {
            vertex.setTextureCoords(tb.get(coords->get3(v1), *currnormal));
            if (tb.needIndices()) {
                pointDetail.setTextureCoordIndex(tindices ? *tindices++ : texidx++);
            }
        }
        else if (tbind != NONE) {
            pointDetail.setTextureCoordIndex(tindices ? *tindices : texidx);
            vertex.setTextureCoords(tb.get(tindices ? *tindices++ : texidx++));
        }
        pointDetail.setCoordinateIndex(v1);
        vertex.setPoint(coords->get3(v1));
        this->shapeVertex(&vertex);

        DO_VERTEX(v2);
        DO_VERTEX(v3);

        if (mode != TRIANGLES) {
            DO_VERTEX(v4);
            if (mode == POLYGON) {
                DO_VERTEX(v5);
                v1 = viptr < viendptr ? *viptr++ : -1;
                while (v1 >= 0) {
                    DO_VERTEX(v1);
                    v1 = viptr < viendptr ? *viptr++ : -1;
                }
                this->endShape();
            }
        }
        faceDetail.incFaceIndex();
        if (mbind == PER_VERTEX_INDEXED) {
            mindices++;
        }
        if (nbind == PER_VERTEX_INDEXED) {
            nindices++;
        }
        if (tindices) {
            tindices++;
        }

        trinr++;
        if (pi == trinr) {
            pi = piptr < piendptr ? *piptr++ : -1;
            while (pi == 0) {
                // It may happen that a part has no triangles
                pi = piptr < piendptr ? *piptr++ : -1;
                if (mbind == PER_PART) {
                    matnr++;
                }
                else if (mbind == PER_PART_INDEXED) {
                    mindices++;
                }
            }
            trinr = 0;
        }
    }
    if (mode != POLYGON) {
        this->endShape();
    }

    if (normalCacheUsed) {
        this->readUnlockNormalCache();
    }

    if (this->vertexProperty.getValue()) {
        state->pop();
    }
}

#undef DO_VERTEX

void SoBrepFaceSet::renderHighlight(SoGLRenderAction* action, SelContextPtr ctx)
{
    if (!ctx || ctx->highlightIndex < 0) {
        return;
    }

    SoState* state = action->getState();
    state->push();

    // FoamCAD BUG-4642: a selected or pre-selected face is drawn in its exact colour whatever the lights
    // are (owner): unlit, so a studio rig, the sun or a coloured light never changes it. Upstream set
    // the colour as emissive over the body's lit diffuse colour, which the lights brightened or tinted.
    SoLazyElement::setEmissive(state, &ctx->highlightColor);
    SoLazyElement::setLightModel(state, SoLazyElement::BASE_COLOR);
    packedColor = ctx->highlightColor.getPackedValue(0.0);
    SoLazyElement::setPacked(state, this, 1, &packedColor, false);
    SoTextureEnabledElement::set(state, this, false);

    Binding mbind = this->findMaterialBinding(state);
    Binding nbind = this->findNormalBinding(state);

    const SoCoordinateElement* coords;
    const SbVec3f* normals;
    const int32_t* cindices;
    int numindices;
    const int32_t* nindices;
    const int32_t* tindices;
    const int32_t* mindices;
    const int32_t* pindices;
    SbBool doTextures;
    SbBool normalCacheUsed;

    SoMaterialBundle mb(action);
    SoTextureCoordinateBundle tb(action, true, false);
    doTextures = tb.needCoordinates();
    SbBool sendNormals = !mb.isColorOnly() || tb.isFunction();

    this->getVertexData(
        state,
        coords,
        normals,
        cindices,
        nindices,
        tindices,
        mindices,
        numindices,
        sendNormals,
        normalCacheUsed
    );

    mb.sendFirst();  // make sure we have the correct material

    int id = ctx->highlightIndex;
    if (id != std::numeric_limits<int>::max() && id >= this->partIndex.getNum()) {
        SoDebugError::postWarning("SoBrepFaceSet::renderHighlight", "highlightIndex out of range");
    }
    else {
        // just in case someone forgot
        if (!mindices) {
            mindices = cindices;
        }
        if (!nindices) {
            nindices = cindices;
        }
        pindices = this->partIndex.getValues(0);

        // coords
        int start = 0;
        int length;
        if (id == std::numeric_limits<int>::max()) {
            length = numindices;
            id = 0;
        }
        else {
            length = (int)pindices[id] * 4;
            for (int i = 0; i < id; i++) {
                start += (int)pindices[i];
            }
            start *= 4;
        }

        // normals
        if (nbind == PER_VERTEX_INDEXED) {
            nindices = &(nindices[start]);
        }
        else if (nbind == PER_VERTEX) {
            normals = &(normals[start]);
        }
        else {
            nbind = OVERALL;
        }

        // materials
        mbind = OVERALL;
        doTextures = false;

        renderShape(
            action,
            false,
            static_cast<const SoGLCoordinateElement*>(coords),
            &(cindices[start]),
            length,
            &(pindices[id]),
            1,
            normals,
            nindices,
            &mb,
            mindices,
            &tb,
            tindices,
            nbind,
            mbind,
            doTextures
        );
    }
    state->pop();

    if (normalCacheUsed) {
        this->readUnlockNormalCache();
    }
}

void SoBrepFaceSet::renderSelection(SoGLRenderAction* action, SelContextPtr ctx, bool push)
{
    if (!ctx || ctx->selectionIndex.empty()) {
        return;
    }

    SoState* state = action->getState();

    if (push) {
        state->push();

        // FoamCAD BUG-4642: a selected or pre-selected face is drawn in its exact colour whatever the lights
        // are (owner): unlit, so a studio rig, the sun or a coloured light never changes it. Upstream set
        // the colour as emissive over the body's lit diffuse colour, which the lights brightened or tinted.
        SoLazyElement::setEmissive(state, &ctx->selectionColor);
        SoLazyElement::setLightModel(state, SoLazyElement::BASE_COLOR);
        packedColor = ctx->selectionColor.getPackedValue(0.0);
        SoLazyElement::setPacked(state, this, 1, &packedColor, false);
        SoTextureEnabledElement::set(state, this, false);
    }

    Binding mbind = this->findMaterialBinding(state);
    Binding nbind = this->findNormalBinding(state);

    const SoCoordinateElement* coords;
    const SbVec3f* normals;
    const int32_t* cindices;
    int numindices;
    const int32_t* nindices;
    const int32_t* tindices;
    const int32_t* mindices;
    const int32_t* pindices;
    SbBool doTextures;
    SbBool normalCacheUsed;

    SoMaterialBundle mb(action);
    SoTextureCoordinateBundle tb(action, true, false);
    doTextures = tb.needCoordinates();
    SbBool sendNormals = !mb.isColorOnly() || tb.isFunction();

    this->getVertexData(
        state,
        coords,
        normals,
        cindices,
        nindices,
        tindices,
        mindices,
        numindices,
        sendNormals,
        normalCacheUsed
    );

    mb.sendFirst();  // make sure we have the correct material

    // just in case someone forgot
    if (!mindices) {
        mindices = cindices;
    }
    if (!nindices) {
        nindices = cindices;
    }
    pindices = this->partIndex.getValues(0);

    if (push) {
        // materials
        mbind = OVERALL;
        doTextures = false;
    }

    for (auto id : ctx->selectionIndex) {
        if (id >= this->partIndex.getNum()) {
            SoDebugError::postWarning("SoBrepFaceSet::renderSelection", "selectionIndex out of range");
            break;
        }
        if (id >= 0 && id == ctx->highlightIndex) {
            continue;
        }

        // coords
        int length = 0;
        int start = 0;
        int numparts = 1;
        // if < 0 then select everything
        if (id < 0) {
            length = numindices;
            id = 0;
        }
        else {
            length = (int)pindices[id] * 4;
            for (int j = 0; j < id; j++) {
                start += (int)pindices[j];
            }
            start *= 4;
        }

        // normals
        const SbVec3f* normals_s = normals;
        const int32_t* nindices_s = nindices;
        if (nbind == PER_VERTEX_INDEXED) {
            nindices_s = &(nindices[start]);
        }
        else if (nbind == PER_VERTEX) {
            normals_s = &(normals[start]);
        }
        else {
            nbind = OVERALL;
        }

        renderShape(
            action,
            false,
            static_cast<const SoGLCoordinateElement*>(coords),
            &(cindices[start]),
            length,
            &(pindices[id]),
            numparts,
            normals_s,
            nindices_s,
            &mb,
            mindices,
            &tb,
            tindices,
            nbind,
            mbind,
            doTextures ? 1 : 0
        );
    }
    if (push) {
        state->pop();
    }

    if (normalCacheUsed) {
        this->readUnlockNormalCache();
    }
}

bool SoBrepFaceSet::VBO::render(
    SoGLRenderAction* action,
    const SoGLCoordinateElement* const vertexlist,
    const int32_t* vertexindices,
    int num_indices,
    const int32_t* partindices,
    int num_partindices,
    const SbVec3f* normals,
    const int32_t* normalindices,
    SoMaterialBundle* const materials,
    const int32_t* matindices,
    SoTextureCoordinateBundle* const texcoords,
    const int32_t* texindices,
    const int nbind,
    const int mbind,
    SbBool texture
)
{
    (void)texcoords;
    (void)texindices;
    (void)texture;
    // FoamCAD BUG-4500: small shapes stay in immediate mode
    if (num_indices / 4 < kVboMinTriangles) {
        return false;
    }
    VboFrame& frame = vboFrame();
    frame.enter();

    SoState* state = action->getState();
    uint32_t contextId = action->getCacheContext();
    // Coin's glue keeps the entry points: no proc-address lookup per draw
    const cc_glglue* glue = cc_glglue_instance(static_cast<int>(contextId));
    auto res = this->vbomap.insert(std::make_pair(contextId, VBO::Buffer()));
    VBO::Buffer& buf = res.first->second;
    if (res.second) {
        cc_glglue_glGenBuffers(glue, 2, buf.myvbo);
        buf.vertex_array_size = 0;
        buf.updateVbo = false;
        buf.vboLoaded = false;
    }
    if (buf.vboLoaded && buf.expected != num_indices) {
        buf.updateVbo = true;
    }

    // vboLoaded: the buffer holds the shape; updateVbo: the shape changed and the buffer is rebuilt. BUG-4500: the
    // build is sliced across frames (glBufferSubData at an offset), resuming where the last slice stopped; it writes
    // one unindexed vertex per triangle corner (position, normal, RGBA bytes) and draws them with glDrawArrays.
    // TODO FINISHING THE COLOR SUPPORT !
    if (!buf.vboLoaded || buf.updateVbo) {
        // the first shape of a frame always gets a slice; later ones only while the frame's budget lasts
        const double remaining = deferSlice ? 0.0 : frame.budget - frame.spent;
        bool done = false;
        if (remaining > 0.0) {
            const auto start = VboClock::now();
            const SbVec3f* coords3d = vertexlist->getArrayPtr3();
            const int numverts = vertexlist->getNum();
            const SbVec3f dummynormal(0, 0, 1);
            if (!buf.building || buf.expected != num_indices) {
                // a new build: reserve the whole buffer, then fill it slice by slice
                buf.building = true;
                buf.expected = num_indices;
                buf.written = 0;
                buf.indexed = 0;
                releaseCornerMap(buf.seen);
                buf.seen.reserve(static_cast<std::size_t>(std::max(numverts, 0)));
                buf.vi = buf.pi_at = buf.mi = buf.no = buf.ni = 0;
                buf.matnr = buf.trinr = 0;
                buf.n1 = buf.n2 = buf.n3 = normals ? normals[0] : dummynormal;
                buf.c1 = buf.c2 = buf.c3 = SoLazyElement::getDiffuse(state, 0);
                buf.vertex_array_size = sizeof(VboVertex) * 3 * static_cast<std::size_t>((num_indices + 3) / 4);
                cc_glglue_glBindBuffer(glue, GL_ARRAY_BUFFER_ARB, buf.myvbo[0]);
                cc_glglue_glBufferData(
                    glue,
                    GL_ARRAY_BUFFER_ARB,
                    static_cast<intptr_t>(buf.vertex_array_size),
                    nullptr,
                    GL_DYNAMIC_DRAW_ARB
                );
                cc_glglue_glBindBuffer(glue, GL_ELEMENT_ARRAY_BUFFER_ARB, buf.myvbo[1]);
                cc_glglue_glBufferData(
                    glue,
                    GL_ELEMENT_ARRAY_BUFFER_ARB,
                    static_cast<intptr_t>(sizeof(uint32_t) * 3 * static_cast<std::size_t>((num_indices + 3) / 4)),
                    nullptr,
                    GL_DYNAMIC_DRAW_ARB
                );

                buf.pi = buf.pi_at < num_partindices ? partindices[buf.pi_at++] : -1;
                while (buf.pi == 0) {
                    // It may happen that a part has no triangles
                    buf.pi = buf.pi_at < num_partindices ? partindices[buf.pi_at++] : -1;
                    if (mbind == PER_PART) {
                        buf.matnr++;
                    }
                    else if (mbind == PER_PART_INDEXED) {
                        buf.mi++;
                    }
                }
            }
            else {
                cc_glglue_glBindBuffer(glue, GL_ARRAY_BUFFER_ARB, buf.myvbo[0]);
                cc_glglue_glBindBuffer(glue, GL_ELEMENT_ARRAY_BUFFER_ARB, buf.myvbo[1]);
            }

            std::vector<VboVertex> chunk;
            chunk.reserve(3 * kVboClockEvery);
            std::vector<uint32_t> ichunk;
            ichunk.reserve(3 * kVboClockEvery);
            auto put = [&chunk, &ichunk, &buf](const SbVec3f& p, const SbVec3f& n, const SbColor& c) {
                VboVertex v;
                p.getValue(v.pos[0], v.pos[1], v.pos[2]);
                n.getValue(v.normal[0], v.normal[1], v.normal[2]);
                const uint32_t rgba = c.getPackedValue();
                v.rgba[0] = static_cast<unsigned char>((rgba >> 24) & 0xFF);
                v.rgba[1] = static_cast<unsigned char>((rgba >> 16) & 0xFF);
                v.rgba[2] = static_cast<unsigned char>((rgba >> 8) & 0xFF);
                v.rgba[3] = static_cast<unsigned char>(rgba & 0xFF);
                const auto at = static_cast<uint32_t>(buf.written + static_cast<int>(chunk.size()));
                const auto hit = buf.seen.try_emplace(v, at);
                if (hit.second) {
                    chunk.push_back(v);
                }
                ichunk.push_back(hit.first->second);
            };
            int sinceClock = 0;
            while (true) {
                if (buf.vi + 2 >= num_indices) {
                    done = true;
                    break;
                }
                const int32_t v1 = vertexindices[buf.vi];
                const int32_t v2 = vertexindices[buf.vi + 1];
                const int32_t v3 = vertexindices[buf.vi + 2];
                // This test is for robustness upon buggy data sets
                if (v1 < 0 || v2 < 0 || v3 < 0 || v1 >= numverts || v2 >= numverts || v3 >= numverts) {
                    done = true;
                    break;
                }
                buf.vi += 3;
                if (buf.vi < num_indices) {
                    buf.vi++;  // v4
                }

                if (mbind == PER_PART) {
                    if (buf.trinr == 0) {
                        materials->send(buf.matnr++, true);
                        buf.c1 = SoLazyElement::getDiffuse(state, buf.matnr - 1);
                        buf.c2 = buf.c1;
                        buf.c3 = buf.c1;
                    }
                }
                else if (mbind == PER_PART_INDEXED) {
                    if (buf.trinr == 0) {
                        materials->send(matindices[buf.mi++], true);
                    }
                }
                else if (mbind == PER_VERTEX || mbind == PER_FACE) {
                    materials->send(buf.matnr++, true);
                }
                else if (mbind == PER_VERTEX_INDEXED || mbind == PER_FACE_INDEXED) {
                    materials->send(matindices[buf.mi++], true);
                }

                if (normals) {
                    if (nbind == PER_VERTEX || nbind == PER_FACE) {
                        buf.n1 = normals[buf.no++];
                    }
                    else if (nbind == PER_VERTEX_INDEXED || nbind == PER_FACE_INDEXED) {
                        buf.n1 = normals[normalindices[buf.ni++]];
                    }
                }
                if (mbind == PER_VERTEX) {
                    materials->send(buf.matnr++, true);
                }
                else if (mbind == PER_VERTEX_INDEXED) {
                    materials->send(matindices[buf.mi++], true);
                }
                if (normals) {
                    if (nbind == PER_VERTEX) {
                        buf.n2 = normals[buf.no++];
                    }
                    else if (nbind == PER_VERTEX_INDEXED) {
                        buf.n2 = normals[normalindices[buf.ni++]];
                    }
                }
                if (mbind == PER_VERTEX) {
                    materials->send(buf.matnr++, true);
                }
                else if (mbind == PER_VERTEX_INDEXED) {
                    materials->send(matindices[buf.mi++], true);
                }
                if (normals) {
                    if (nbind == PER_VERTEX) {
                        buf.n3 = normals[buf.no++];
                    }
                    else if (nbind == PER_VERTEX_INDEXED) {
                        buf.n3 = normals[normalindices[buf.ni++]];
                    }
                }
                if (nbind == PER_VERTEX_INDEXED) {
                    buf.ni++;
                }

                put(coords3d[v1], buf.n1, buf.c1);
                put(coords3d[v2], buf.n2, buf.c2);
                put(coords3d[v3], buf.n3, buf.c3);

                buf.trinr++;
                if (buf.pi == buf.trinr) {
                    buf.pi = buf.pi_at < num_partindices ? partindices[buf.pi_at++] : -1;
                    while (buf.pi == 0) {
                        // It may happen that a part has no triangles
                        buf.pi = buf.pi_at < num_partindices ? partindices[buf.pi_at++] : -1;
                        if (mbind == PER_PART) {
                            buf.matnr++;
                        }
                        else if (mbind == PER_PART_INDEXED) {
                            buf.mi++;
                        }
                    }
                    buf.trinr = 0;
                }

                if (++sinceClock == kVboClockEvery) {
                    sinceClock = 0;
                    cc_glglue_glBufferSubData(
                        glue,
                        GL_ARRAY_BUFFER_ARB,
                        static_cast<intptr_t>(sizeof(VboVertex) * buf.written),
                        static_cast<intptr_t>(sizeof(VboVertex) * chunk.size()),
                        chunk.data()
                    );
                    buf.written += static_cast<int>(chunk.size());
                    chunk.clear();
                    cc_glglue_glBufferSubData(
                        glue,
                        GL_ELEMENT_ARRAY_BUFFER_ARB,
                        static_cast<intptr_t>(sizeof(uint32_t) * buf.indexed),
                        static_cast<intptr_t>(sizeof(uint32_t) * ichunk.size()),
                        ichunk.data()
                    );
                    buf.indexed += static_cast<int>(ichunk.size());
                    ichunk.clear();
                    if (vboMs(start, VboClock::now()) >= remaining) {
                        break;
                    }
                }
            }
            if (!chunk.empty()) {
                cc_glglue_glBufferSubData(
                    glue,
                    GL_ARRAY_BUFFER_ARB,
                    static_cast<intptr_t>(sizeof(VboVertex) * buf.written),
                    static_cast<intptr_t>(sizeof(VboVertex) * chunk.size()),
                    chunk.data()
                );
                buf.written += static_cast<int>(chunk.size());
            }
            if (!ichunk.empty()) {
                cc_glglue_glBufferSubData(
                    glue,
                    GL_ELEMENT_ARRAY_BUFFER_ARB,
                    static_cast<intptr_t>(sizeof(uint32_t) * buf.indexed),
                    static_cast<intptr_t>(sizeof(uint32_t) * ichunk.size()),
                    ichunk.data()
                );
                buf.indexed += static_cast<int>(ichunk.size());
            }
            cc_glglue_glBindBuffer(glue, GL_ARRAY_BUFFER_ARB, 0);
            cc_glglue_glBindBuffer(glue, GL_ELEMENT_ARRAY_BUFFER_ARB, 0);
            frame.spent += vboMs(start, VboClock::now());
        }

        if (!done) {
            // not complete: this frame draws the shape in immediate mode, keeps it out of the render caches, and
            // asks for the next frame, which builds the next slice
            SoCacheElement::invalidate(state);
            Gui::SoGLVBOActivatedElement::markIncomplete();  // BUG-4558: the repaint draws the scene again
            if (!frame.redrawPosted) {
                frame.redrawPosted = true;
                QOpenGLWidget* widget = nullptr;
                Gui::SoGLWidgetElement::get(state, widget);
                if (widget) {
                    QTimer::singleShot(kVboRedrawGapMs, widget, [widget]() { widget->update(); });
                }
            }
            return false;
        }
        buf.building = false;
        releaseCornerMap(buf.seen);  // the corner map is only needed while building
        buf.vboLoaded = true;
        buf.updateVbo = false;
    }

    // This is the VBO rendering code
    cc_glglue_glBindBuffer(glue, GL_ARRAY_BUFFER_ARB, buf.myvbo[0]);

    glEnableClientState(GL_VERTEX_ARRAY);
    glEnableClientState(GL_NORMAL_ARRAY);
    glEnableClientState(GL_COLOR_ARRAY);

    glVertexPointer(3, GL_FLOAT, sizeof(VboVertex), nullptr);
    glNormalPointer(GL_FLOAT, sizeof(VboVertex), (GLvoid*)(3 * sizeof(GLfloat)));
    glColorPointer(4, GL_UNSIGNED_BYTE, sizeof(VboVertex), (GLvoid*)(6 * sizeof(GLfloat)));

    cc_glglue_glBindBuffer(glue, GL_ELEMENT_ARRAY_BUFFER_ARB, buf.myvbo[1]);
    glDrawElements(GL_TRIANGLES, buf.indexed, GL_UNSIGNED_INT, nullptr);  // BUG-1673: shared vertices
    cc_glglue_glBindBuffer(glue, GL_ELEMENT_ARRAY_BUFFER_ARB, 0);

    glDisableClientState(GL_COLOR_ARRAY);
    glDisableClientState(GL_NORMAL_ARRAY);
    glDisableClientState(GL_VERTEX_ARRAY);
    cc_glglue_glBindBuffer(glue, GL_ARRAY_BUFFER_ARB, 0);
    return true;
}

void SoBrepFaceSet::renderShape(
    SoGLRenderAction* action,
    SbBool hasVBO,
    const SoGLCoordinateElement* const vertexlist,
    const int32_t* vertexindices,
    int num_indices,
    const int32_t* partindices,
    int num_partindices,
    const SbVec3f* normals,
    const int32_t* normalindices,
    SoMaterialBundle* const materials,
    const int32_t* matindices,
    SoTextureCoordinateBundle* const texcoords,
    const int32_t* texindices,
    const int nbind,
    const int mbind,
    SbBool texture
)
{
    // Can we use vertex buffer objects?
    if (hasVBO) {
        int nbinding = nbind;
        SoState* state = action->getState();
        if (SoLazyElement::getLightModel(state) == SoLazyElement::BASE_COLOR) {
            // if no shading is set then the normals are all equal
            nbinding = static_cast<int>(OVERALL);
        }
        // FoamCAD BUG-2226 (R31 G1a-c): in a new shape's first frame renderArrays builds its runs (about 12 ms on
        // plate900's 522k triangles) and a 12 ms buffer slice came on top, with the edge set's first pass, in one
        // 53-85 ms frame. That slice waits for the next frame, once per node change; the frame draws the arrays as it
        // did while the buffer was incomplete, so the picture is the same.
        const bool runsDue = faceArraysOn && !texture && vertexindices == this->coordIndex.getValues(0)
            && (arrayKey != this->getNodeId() || arrayVertexCount != vertexlist->getNum());
        PRIVATE(this)->deferSlice = runsDue && vboDeferredFor != this->getNodeId();
        if (PRIVATE(this)->deferSlice) {
            vboDeferredFor = this->getNodeId();
        }
        // FoamCAD BUG-4500: false = immediate mode this frame (a small shape, or its buffer is still being built)
        if (PRIVATE(this)->render(
            action,
            vertexlist,
            vertexindices,
            num_indices,
            partindices,
            num_partindices,
            normals,
            normalindices,
            materials,
            matindices,
            texcoords,
            texindices,
            nbinding,
            mbind,
            texture
        )) {
            return;
        }
    }

    // FoamCAD BUG-2226/4471: the plain draw as vertex arrays (same picture, a fraction of the CPU per frame)
    if (!texture
        && renderArrays(
            action,
            vertexlist,
            vertexindices,
            num_indices,
            partindices,
            num_partindices,
            normals,
            normalindices,
            materials,
            matindices,
            nbind,
            mbind
        )) {
        return;
    }

    int texidx = 0;

    const SbVec3f* coords3d = nullptr;
    coords3d = vertexlist->getArrayPtr3();

    const int32_t* viptr = vertexindices;
    const int32_t* viendptr = viptr + num_indices;
    const int32_t* piptr = partindices;
    const int32_t* piendptr = piptr + num_partindices;
    int32_t v1, v2, v3, v4, pi;
    SbVec3f dummynormal(0, 0, 1);
    int numverts = vertexlist->getNum();

    const SbVec3f* currnormal = &dummynormal;
    if (normals) {
        currnormal = normals;
    }

    int matnr = 0;
    int trinr = 0;

    // Legacy code without VBO support
    pi = piptr < piendptr ? *piptr++ : -1;
    while (pi == 0) {
        // It may happen that a part has no triangles
        pi = piptr < piendptr ? *piptr++ : -1;
        if (mbind == PER_PART) {
            matnr++;
        }
        else if (mbind == PER_PART_INDEXED) {
            matindices++;
        }
    }

    glBegin(GL_TRIANGLES);
    while (viptr + 2 < viendptr) {
        v1 = *viptr++;
        v2 = *viptr++;
        v3 = *viptr++;
        if (v1 < 0 || v2 < 0 || v3 < 0 || v1 >= numverts || v2 >= numverts || v3 >= numverts) {
            break;
        }
        v4 = viptr < viendptr ? *viptr++ : -1;
        (void)v4;
        /* vertex 1 *********************************************************/
        if (mbind == PER_PART) {
            if (trinr == 0) {
                materials->send(matnr++, true);
            }
        }
        else if (mbind == PER_PART_INDEXED) {
            if (trinr == 0) {
                materials->send(*matindices++, true);
            }
        }
        else if (mbind == PER_VERTEX || mbind == PER_FACE) {
            materials->send(matnr++, true);
        }
        else if (mbind == PER_VERTEX_INDEXED || mbind == PER_FACE_INDEXED) {
            materials->send(*matindices++, true);
        }

        if (normals) {
            if (nbind == PER_VERTEX || nbind == PER_FACE) {
                currnormal = normals++;
                glNormal3fv((const GLfloat*)currnormal);
            }
            else if (nbind == PER_VERTEX_INDEXED || nbind == PER_FACE_INDEXED) {
                currnormal = &normals[*normalindices++];
                glNormal3fv((const GLfloat*)currnormal);
            }
        }

        if (texture) {
            texcoords->send(texindices ? *texindices++ : texidx++, vertexlist->get3(v1), *currnormal);
        }
        glVertex3fv((const GLfloat*)(coords3d + v1));

        /* vertex 2 *********************************************************/
        if (mbind == PER_VERTEX) {
            materials->send(matnr++, true);
        }
        else if (mbind == PER_VERTEX_INDEXED) {
            materials->send(*matindices++, true);
        }

        if (normals) {
            if (nbind == PER_VERTEX) {
                currnormal = normals++;
                glNormal3fv((const GLfloat*)currnormal);
            }
            else if (nbind == PER_VERTEX_INDEXED) {
                currnormal = &normals[*normalindices++];
                glNormal3fv((const GLfloat*)currnormal);
            }
        }

        if (texture) {
            texcoords->send(texindices ? *texindices++ : texidx++, vertexlist->get3(v2), *currnormal);
        }

        glVertex3fv((const GLfloat*)(coords3d + v2));

        /* vertex 3 *********************************************************/
        if (mbind == PER_VERTEX) {
            materials->send(matnr++, true);
        }
        else if (mbind == PER_VERTEX_INDEXED) {
            materials->send(*matindices++, true);
        }

        if (normals) {
            if (nbind == PER_VERTEX) {
                currnormal = normals++;
                glNormal3fv((const GLfloat*)currnormal);
            }
            else if (nbind == PER_VERTEX_INDEXED) {
                currnormal = &normals[*normalindices++];
                glNormal3fv((const GLfloat*)currnormal);
            }
        }

        if (texture) {
            texcoords->send(texindices ? *texindices++ : texidx++, vertexlist->get3(v3), *currnormal);
        }

        glVertex3fv((const GLfloat*)(coords3d + v3));

        if (mbind == PER_VERTEX_INDEXED) {
            matindices++;
        }

        if (nbind == PER_VERTEX_INDEXED) {
            normalindices++;
        }

        if (texture && texindices) {
            texindices++;
        }

        trinr++;
        if (pi == trinr) {
            pi = piptr < piendptr ? *piptr++ : -1;
            while (pi == 0) {
                // It may happen that a part has no triangles
                pi = piptr < piendptr ? *piptr++ : -1;
                if (mbind == PER_PART) {
                    matnr++;
                }
                else if (mbind == PER_PART_INDEXED) {
                    matindices++;
                }
            }
            trinr = 0;
        }
    }
    glEnd();
}

// FoamCAD BUG-1673 (exact select): a pick ray goes through every face set whose box it crosses, and Coin generates
// all of its triangles (a SoPrimitiveVertex per corner) to test them: on the 2000-body exact assembly one click ran
// three such picks of 20-30 ms each (lane-K probe 18). A plain pass over the "v1 v2 v3 -1" triangles first: when the
// ray (an infinite line, before the near/far test) misses all of them, with a margin, Coin's pass cannot hit either and
// is skipped. Any hit, any other layout, vertexProperty or 2D/4D coordinates: Coin's pick as before.
void SoBrepFaceSet::rayPick(SoRayPickAction* action)
{
    if (!this->shouldRayPick(action)) {
        return;
    }
    const SoCoordinateElement* coords = SoCoordinateElement::getInstance(action->getState());
    if (this->vertexProperty.getValue() || !coords->is3D()) {
        inherited::rayPick(action);
        return;
    }
    this->computeObjectSpaceRay(action);
    const SbLine& line = action->getLine();
    const SbVec3f& org = line.getPosition();
    const SbVec3f& dir = line.getDirection();
    const SbVec3f* points = coords->getArrayPtr3();
    const int32_t numcoords = coords->getNum();
    const int32_t* ptr = this->coordIndex.getValues(0);
    const int32_t num = this->coordIndex.getNum();
    const float slack = 1e-3f;  // barycentric margin: rounding never turns a Coin hit into a miss here
    for (int32_t at = 0; at + 2 < num; at += 4) {
        const int32_t a = ptr[at], b = ptr[at + 1], c = ptr[at + 2];
        if (a < 0 || b < 0 || c < 0 || a >= numcoords || b >= numcoords || c >= numcoords
            || (at + 3 < num && ptr[at + 3] >= 0)) {
            inherited::rayPick(action);
            return;
        }
        const SbVec3f e1 = points[b] - points[a];
        const SbVec3f e2 = points[c] - points[a];
        const SbVec3f p = dir.cross(e2);
        const float det = e1.dot(p);
        const float scale = e1.length() * e2.length();
        if (!(std::fabs(det) > 1e-7f * scale)) {
            continue;  // a degenerate triangle, or the ray along its plane: nothing for Coin to hit either
        }
        const float inv = 1.0f / det;
        const SbVec3f s = org - points[a];
        const float u = s.dot(p) * inv;
        if (u < -slack || u > 1.0f + slack) {
            continue;
        }
        const SbVec3f q = s.cross(e1);
        const float v = dir.dot(q) * inv;
        if (v < -slack || u + v > 1.0f + slack) {
            continue;
        }
        inherited::rayPick(action);  // a candidate: Coin's own pick decides
        return;
    }
}

SoDetail* SoBrepFaceSet::createTriangleDetail(
    SoRayPickAction* action,
    const SoPrimitiveVertex* v1,
    const SoPrimitiveVertex* v2,
    const SoPrimitiveVertex* v3,
    SoPickedPoint* pp
)
{
    SoDetail* detail = inherited::createTriangleDetail(action, v1, v2, v3, pp);
    const int32_t* indices = this->partIndex.getValues(0);
    int num = this->partIndex.getNum();
    if (indices) {
        SoFaceDetail* face_detail = static_cast<SoFaceDetail*>(detail);
        int index = face_detail->getFaceIndex();
        int count = 0;
        for (int i = 0; i < num; i++) {
            count += indices[i];
            if (index < count) {
                face_detail->setPartIndex(i);
                break;
            }
        }
    }
    return detail;
}

SoBrepFaceSet::Binding SoBrepFaceSet::findMaterialBinding(SoState* const state) const
{
    Binding binding = OVERALL;
    SoMaterialBindingElement::Binding matbind = SoMaterialBindingElement::get(state);

    switch (matbind) {
        case SoMaterialBindingElement::OVERALL:
            binding = OVERALL;
            break;
        case SoMaterialBindingElement::PER_VERTEX:
            binding = PER_VERTEX;
            break;
        case SoMaterialBindingElement::PER_VERTEX_INDEXED:
            binding = PER_VERTEX_INDEXED;
            break;
        case SoMaterialBindingElement::PER_PART:
            binding = PER_PART;
            break;
        case SoMaterialBindingElement::PER_FACE:
            binding = PER_FACE;
            break;
        case SoMaterialBindingElement::PER_PART_INDEXED:
            binding = PER_PART_INDEXED;
            break;
        case SoMaterialBindingElement::PER_FACE_INDEXED:
            binding = PER_FACE_INDEXED;
            break;
        default:
            break;
    }
    return binding;
}

SoBrepFaceSet::Binding SoBrepFaceSet::findNormalBinding(SoState* const state) const
{
    Binding binding = PER_VERTEX_INDEXED;
    SoNormalBindingElement::Binding normbind
        = (SoNormalBindingElement::Binding)SoNormalBindingElement::get(state);

    switch (normbind) {
        case SoNormalBindingElement::OVERALL:
            binding = OVERALL;
            break;
        case SoNormalBindingElement::PER_VERTEX:
            binding = PER_VERTEX;
            break;
        case SoNormalBindingElement::PER_VERTEX_INDEXED:
            binding = PER_VERTEX_INDEXED;
            break;
        case SoNormalBindingElement::PER_PART:
            binding = PER_PART;
            break;
        case SoNormalBindingElement::PER_FACE:
            binding = PER_FACE;
            break;
        case SoNormalBindingElement::PER_PART_INDEXED:
            binding = PER_PART_INDEXED;
            break;
        case SoNormalBindingElement::PER_FACE_INDEXED:
            binding = PER_FACE_INDEXED;
            break;
        default:
            break;
    }
    return binding;
}

#undef PRIVATE
