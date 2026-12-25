// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2011 Juergen Riegel <juergen.riegel@web.de>             *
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

#include <Bnd_Box.hxx>
#include <BRep_Tool.hxx>
#include <BRepBndLib.hxx>
#include <BRepBuilderAPI_Copy.hxx>
#include <BRepBuilderAPI_MakeVertex.hxx>
#include <BRepExtrema_DistShapeShape.hxx>
#include <Precision.hxx>
#include <TopExp.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Edge.hxx>
#include <TopoDS_Face.hxx>
#include <TopoDS_Shape.hxx>
#include <TopoDS_Vertex.hxx>
#include <TopTools_IndexedMapOfShape.hxx>

#include <QAction>
#include <QCoreApplication>
#include <QMenu>
#include <cstring>
#include <sstream>

#include <Inventor/SoPickedPoint.h>
#include <Inventor/details/SoFaceDetail.h>
#include <Inventor/details/SoLineDetail.h>
#include <Inventor/details/SoPointDetail.h>
#include <Inventor/errors/SoDebugError.h>
#include <Inventor/nodes/SoCoordinate3.h>
#include <Inventor/nodes/SoDrawStyle.h>
#include <Inventor/nodes/SoMaterial.h>
#include <Inventor/nodes/SoMaterialBinding.h>
#include <Inventor/nodes/SoNormal.h>
#include <Inventor/nodes/SoNormalBinding.h>
#include <Inventor/nodes/SoPickStyle.h>
#include <Inventor/nodes/SoPolygonOffset.h>
#include <Inventor/nodes/SoSeparator.h>
#include <Inventor/nodes/SoShapeHints.h>

#include <boost/algorithm/string/predicate.hpp>

#include <App/Application.h>
#include <App/Document.h>
#include <Base/Console.h>
#include <Base/Parameter.h>
#include <Base/Tools.h>

#include <Gui/BitmapFactory.h>
#include <Gui/Control.h>
#include <Gui/Selection/SoFCSelectionAction.h>
#include <Gui/Selection/SoFCUnifiedSelection.h>
#include <Gui/ViewParams.h>
#include <Gui/Utilities.h>

#include <Mod/Part/App/DisplayMesh.h>
#include <Mod/Part/App/PropertyTopoShape.h>
#include <Mod/Part/App/Tools.h>

#include "DisplayApplyQueue.h"
#include "ViewProviderExt.h"
#include "ViewProviderPartExtPy.h"
#include "SoBrepEdgeSet.h"
#include "SoBrepFaceSet.h"
#include "SoBrepPointSet.h"
#include "TaskFaceAppearances.h"


FC_LOG_LEVEL_INIT("Part", true, true)

namespace
{
// FoamCAD (PLAN-019 P4): everything the display mesh depends on besides the shape. BUG-2167: the display
// deflection grows with the bounding box, so on a 100 m model curves show as metre-long straight segments.
// Mod/Part/MeshDeviationMaxAbsolute (mm, 0 = off) caps it; upstream left the same cap commented out in
// updateVisual (forum t=77521).
Part::DisplayMeshParams displayParams(double deviation, double angularDeflection, bool normalsFromUV)
{
    Part::DisplayMeshParams params;
    params.deviation = deviation;
    params.angularDeg = angularDeflection;
    params.normalsFromUV = normalsFromUV;
    const auto hPart = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Part"
    );
    params.maxDeflection = hPart->GetFloat("MeshDeviationMaxAbsolute", 0.0);
    // BUG-2268: the angle each object stores (28.5 deg in every older file) facets mid-size curved bodies;
    // Mod/Part/MeshAngularDeflectionMax (degrees, 0 = off) caps it at draw time.
    params.maxAngularDeg = hPart->GetFloat("MeshAngularDeflectionMax", 0.0);
    return params;
}

// FoamCAD (PLAN-019 P4): copies a DisplayMesh into the Coin nodes (what setupCoinGeometry used to fill in place).
void fillNodes(
    const Part::DisplayMesh& mesh,
    SoCoordinate3* coords,
    PartGui::SoBrepFaceSet* faceset,
    SoNormal* norm,
    PartGui::SoBrepEdgeSet* lineset,
    PartGui::SoBrepPointSet* nodeset
)
{
    static_assert(sizeof(SbVec3f) == 3 * sizeof(float), "SbVec3f must be three packed floats");
    const auto setVectors = [](SoMFVec3f& field, const std::vector<float>& values) {
        const int count = static_cast<int>(values.size() / 3);
        field.setNum(count);
        if (count > 0) {
            SbVec3f* data = field.startEditing();
            std::memcpy(data, values.data(), values.size() * sizeof(float));
            field.finishEditing();
        }
    };
    const auto setInts = [](SoMFInt32& field, const std::vector<int32_t>& values) {
        const int count = static_cast<int>(values.size());
        field.setNum(count);
        if (count > 0) {
            int32_t* data = field.startEditing();
            std::memcpy(data, values.data(), values.size() * sizeof(int32_t));
            field.finishEditing();
        }
    };
    setVectors(coords->point, mesh.coords);
    setVectors(norm->vector, mesh.normals);
    setInts(faceset->coordIndex, mesh.faceIndex);
    setInts(faceset->partIndex, mesh.partIndex);
    setInts(lineset->coordIndex, mesh.lineIndex);
    nodeset->startIndex.setValue(mesh.vertexStart);
    faceset->setMovingMesh(nullptr);  // FoamCAD (BUG-4471): made for the old arrays
    if (mesh.faceBoundsValid) {  // FoamCAD BUG-2226 (R31): the first frame's bounding box, made with the mesh
        faceset->presetBBox(mesh.faceBounds, mesh.faceSum, mesh.faceCorners, coords);
    }
}
}  // namespace

using namespace PartGui;

PROPERTY_SOURCE(PartGui::ViewProviderPartExt, Gui::ViewProviderGeometryObject)


//**************************************************************************
// Construction/Destruction

App::PropertyFloatConstraint::Constraints ViewProviderPartExt::sizeRange = {1.0, 64.0, 1.0};
App::PropertyFloatConstraint::Constraints ViewProviderPartExt::tessRange = {0.01, 100.0, 0.01};
App::PropertyQuantityConstraint::Constraints ViewProviderPartExt::angDeflectionRange
    = {1.0, 180.0, 0.05};
const char* ViewProviderPartExt::LightingEnums[] = {"One side", "Two side", nullptr};
const char* ViewProviderPartExt::DrawStyleEnums[] = {"Solid", "Dashed", "Dotted", "Dashdot", nullptr};

ViewProviderPartExt::ViewProviderPartExt()
{
    texture.initExtension(this);

    VisualTouched = true;
    forceUpdateCount = 0;
    NormalsFromUV = true;

    // get default line color
    unsigned long lcol = Gui::ViewParams::instance()->getDefaultShapeLineColor();  // dark grey
                                                                                   // (25,25,25)
    float lr, lg, lb;
    lr = ((lcol >> 24) & 0xff) / 255.0;
    lg = ((lcol >> 16) & 0xff) / 255.0;
    lb = ((lcol >> 8) & 0xff) / 255.0;
    // get default vertex color
    unsigned long vcol = Gui::ViewParams::instance()->getDefaultShapeVertexColor();
    float vr, vg, vb;
    vr = ((vcol >> 24) & 0xff) / 255.0;
    vg = ((vcol >> 16) & 0xff) / 255.0;
    vb = ((vcol >> 8) & 0xff) / 255.0;
    int lwidth = Gui::ViewParams::instance()->getDefaultShapeLineWidth();
    int psize = Gui::ViewParams::instance()->getDefaultShapePointSize();


    ParameterGrp::handle hPart = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Part"
    );
    NormalsFromUV = hPart->GetBool("NormalsFromUVNodes", NormalsFromUV);

    long twoside = hPart->GetBool("TwoSideRendering", true) ? 1 : 0;

    // Let the user define a custom lower limit but a value less than
    // OCCT's epsilon is not allowed
    double lowerLimit = hPart->GetFloat("MinimumDeviation", tessRange.LowerBound);
    lowerLimit = std::max(lowerLimit, Precision::Confusion());
    tessRange.LowerBound = lowerLimit;

    static const char* osgroup = "Object Style";

    App::Material lmat;
    lmat.ambientColor.set(0.2f, 0.2f, 0.2f);
    lmat.diffuseColor.set(lr, lg, lb);
    lmat.specularColor.set(0.0f, 0.0f, 0.0f);
    lmat.emissiveColor.set(0.0f, 0.0f, 0.0f);
    lmat.shininess = 1.0f;
    lmat.transparency = 0.0f;

    App::Material vmat;
    vmat.ambientColor.set(0.2f, 0.2f, 0.2f);
    vmat.diffuseColor.set(vr, vg, vb);
    vmat.specularColor.set(0.0f, 0.0f, 0.0f);
    vmat.emissiveColor.set(0.0f, 0.0f, 0.0f);
    vmat.shininess = 1.0f;
    vmat.transparency = 0.0f;

    ADD_PROPERTY_TYPE(LineMaterial, (lmat), osgroup, App::Prop_None, "Object line material.");
    ADD_PROPERTY_TYPE(PointMaterial, (vmat), osgroup, App::Prop_None, "Object point material.");
    ADD_PROPERTY_TYPE(LineColor, (lmat.diffuseColor), osgroup, App::Prop_None, "Set object line color.");
    ADD_PROPERTY_TYPE(PointColor, (vmat.diffuseColor), osgroup, App::Prop_None, "Set object point color");
    ADD_PROPERTY_TYPE(
        PointColorArray,
        (PointColor.getValue()),
        osgroup,
        App::Prop_None,
        "Object point color array."
    );
    ADD_PROPERTY_TYPE(
        LineColorArray,
        (LineColor.getValue()),
        osgroup,
        App::Prop_None,
        "Object line color array."
    );
    ADD_PROPERTY_TYPE(LineWidth, (lwidth), osgroup, App::Prop_None, "Set object line width.");
    LineWidth.setConstraints(&sizeRange);
    PointSize.setConstraints(&sizeRange);
    ADD_PROPERTY_TYPE(PointSize, (psize), osgroup, App::Prop_None, "Set object point size.");
    ADD_PROPERTY_TYPE(
        Deviation,
        (0.5f),
        osgroup,
        App::Prop_None,
        "Sets the accuracy of the polygonal representation of the model\n"
        "in the 3D view (tessellation). Lower values indicate better quality.\n"
        "The value is in percent of object's size."
    );
    Deviation.setConstraints(&tessRange);
    ADD_PROPERTY_TYPE(
        AngularDeflection,
        (28.5),
        osgroup,
        App::Prop_None,
        "Specify how finely to generate the mesh for rendering on screen or when exporting.\n"
        "The default value is 28.5 degrees, or 0.5 radians. The smaller the value\n"
        "the smoother the appearance in the 3D view, and the finer the mesh that will be exported."
    );
    AngularDeflection.setConstraints(&angDeflectionRange);
    ADD_PROPERTY_TYPE(Lighting, (twoside), osgroup, App::Prop_None, "Set object lighting.");
    Lighting.setEnums(LightingEnums);
    ADD_PROPERTY_TYPE(
        DrawStyle,
        ((long int)0),
        osgroup,
        App::Prop_None,
        "Defines the style of the edges in the 3D view."
    );
    DrawStyle.setEnums(DrawStyleEnums);
    ADD_PROPERTY_TYPE(
        ShowPlacement,
        (false),
        "Display Options",
        App::Prop_None,
        "If true, placement of object is additionally rendered."
    );
    // FoamCAD (PLAN-019 P4): lets Python overlays (face_hide, ...) re-apply after an asynchronous mesh swap
    ADD_PROPERTY_TYPE(
        MeshGeneration,
        (0),
        "Display Options",
        (App::PropertyType)(App::Prop_Hidden | App::Prop_NoPersist | App::Prop_Output | App::Prop_ReadOnly),
        "Counts the display meshes drawn after a background build."
    );
    ADD_PROPERTY_TYPE(
        MeshStale,
        (false),
        "Display Options",
        (App::PropertyType)(App::Prop_Hidden | App::Prop_NoPersist | App::Prop_Output | App::Prop_ReadOnly),
        "True while the shown mesh belongs to the previous shape and a new one is being built."
    );
    MeshGeneration.setStatus(App::Property::NoModify, true);
    MeshStale.setStatus(App::Property::NoModify, true);

    coords = new SoCoordinate3();
    coords->ref();
    faceset = new SoBrepFaceSet();
    faceset->setViewProvider(this);
    faceset->ref();
    norm = new SoNormal;
    norm->ref();
    normb = new SoNormalBinding;
    normb->value = SoNormalBinding::PER_VERTEX_INDEXED;
    normb->ref();
    lineset = new SoBrepEdgeSet();
    lineset->setViewProvider(this);
    lineset->ref();
    nodeset = new SoBrepPointSet();
    nodeset->setViewProvider(this);
    nodeset->ref();

    pcFaceBind = new SoMaterialBinding();
    pcFaceBind->ref();
    pcFaceBind->setName("FaceBind");

    pcLineBind = new SoMaterialBinding();
    pcLineBind->ref();
    pcLineBind->setName("LineBind");
    pcLineMaterial = new SoMaterial;
    pcLineMaterial->ref();
    pcLineMaterial->setName("LineMaterial");
    LineMaterial.touch();

    pcPointBind = new SoMaterialBinding();
    pcPointBind->ref();
    pcPointBind->setName("PointBind");
    pcPointMaterial = new SoMaterial;
    pcPointMaterial->ref();
    pcPointMaterial->setName("PointMaterial");
    PointMaterial.touch();

    pcLineStyle = new SoDrawStyle();
    pcLineStyle->ref();
    pcLineStyle->style = SoDrawStyle::LINES;
    pcLineStyle->lineWidth = LineWidth.getValue();
    pcLineStyle->setName("LineStyle");

    pcPointStyle = new SoDrawStyle();
    pcPointStyle->ref();
    pcPointStyle->style = SoDrawStyle::POINTS;
    pcPointStyle->pointSize = PointSize.getValue();
    pcPointStyle->setName("PointStyle");

    pShapeHints = new SoShapeHints;
    pShapeHints->shapeType = SoShapeHints::UNKNOWN_SHAPE_TYPE;
    pShapeHints->ref();
    Lighting.touch();
    DrawStyle.touch();

    sPixmap = "Part_3D_object";
    loadParameter();
}

ViewProviderPartExt::~ViewProviderPartExt()
{
    *meshAlive = false;
    cancelDisplayJob(true);  // FoamCAD (PLAN-019 P4)
    // FoamCAD (BUG-5070): a path or another group can keep the nodes and draw them after this
    faceset->setViewProvider(nullptr);
    lineset->setViewProvider(nullptr);
    nodeset->setViewProvider(nullptr);
    pcFaceBind->unref();
    pcLineBind->unref();
    pcPointBind->unref();
    pcLineMaterial->unref();
    pcPointMaterial->unref();
    pcLineStyle->unref();
    pcPointStyle->unref();
    pShapeHints->unref();
    coords->unref();
    faceset->unref();
    norm->unref();
    normb->unref();
    lineset->unref();
    nodeset->unref();
}

PyObject* ViewProviderPartExt::getPyObject()
{
    if (!pyViewObject) {
        pyViewObject = new ViewProviderPartExtPy(this);
    }
    pyViewObject->IncRef();
    return pyViewObject;
}

void ViewProviderPartExt::onChanged(const App::Property* prop)
{
    // The lower limit of the deviation has been increased to avoid
    // to freeze the GUI
    if (prop == &Deviation) {
        lastRenderedShape = {};
        if (isUpdateForced() || Visibility.getValue()) {
            updateVisual();
        }
        else {
            VisualTouched = true;
        }
    }
    if (prop == &AngularDeflection) {
        lastRenderedShape = {};
        if (isUpdateForced() || Visibility.getValue()) {
            updateVisual();
        }
        else {
            VisualTouched = true;
        }
    }
    if (prop == &LineWidth) {
        pcLineStyle->lineWidth = LineWidth.getValue();
    }
    else if (prop == &PointSize) {
        pcPointStyle->pointSize = PointSize.getValue();
    }
    else if (prop == &LineColor) {
        const Base::Color& c = LineColor.getValue();
        pcLineMaterial->diffuseColor.setValue(c.r, c.g, c.b);
        if (c != LineMaterial.getValue().diffuseColor) {
            LineMaterial.setDiffuseColor(c);
        }
        LineColorArray.setValue(LineColor.getValue());
    }
    else if (prop == &PointColor) {
        const Base::Color& c = PointColor.getValue();
        pcPointMaterial->diffuseColor.setValue(c.r, c.g, c.b);
        if (c != PointMaterial.getValue().diffuseColor) {
            PointMaterial.setDiffuseColor(c);
        }
        PointColorArray.setValue(PointColor.getValue());
    }
    else if (prop == &LineMaterial) {
        const App::Material& Mat = LineMaterial.getValue();
        if (LineColor.getValue() != Mat.diffuseColor) {
            LineColor.setValue(Mat.diffuseColor);
        }
        pcLineMaterial->ambientColor
            .setValue(Mat.ambientColor.r, Mat.ambientColor.g, Mat.ambientColor.b);
        pcLineMaterial->diffuseColor
            .setValue(Mat.diffuseColor.r, Mat.diffuseColor.g, Mat.diffuseColor.b);
        pcLineMaterial->specularColor
            .setValue(Mat.specularColor.r, Mat.specularColor.g, Mat.specularColor.b);
        pcLineMaterial->emissiveColor
            .setValue(Mat.emissiveColor.r, Mat.emissiveColor.g, Mat.emissiveColor.b);
        pcLineMaterial->shininess.setValue(Mat.shininess);
        pcLineMaterial->transparency.setValue(Mat.transparency);
    }
    else if (prop == &PointMaterial) {
        const App::Material& Mat = PointMaterial.getValue();
        if (PointColor.getValue() != Mat.diffuseColor) {
            PointColor.setValue(Mat.diffuseColor);
        }
        pcPointMaterial->ambientColor
            .setValue(Mat.ambientColor.r, Mat.ambientColor.g, Mat.ambientColor.b);
        pcPointMaterial->diffuseColor
            .setValue(Mat.diffuseColor.r, Mat.diffuseColor.g, Mat.diffuseColor.b);
        pcPointMaterial->specularColor
            .setValue(Mat.specularColor.r, Mat.specularColor.g, Mat.specularColor.b);
        pcPointMaterial->emissiveColor
            .setValue(Mat.emissiveColor.r, Mat.emissiveColor.g, Mat.emissiveColor.b);
        pcPointMaterial->shininess.setValue(Mat.shininess);
        pcPointMaterial->transparency.setValue(Mat.transparency);
    }
    else if (prop == &PointColorArray) {
        setHighlightedPoints(PointColorArray.getValues());
    }
    else if (prop == &LineColorArray) {
        setHighlightedEdges(LineColorArray.getValues());
    }
    else if (prop == &_diffuseColor) {
        // Used to load the old DiffuseColor values asynchronously
        std::vector<Base::Color> colors = _diffuseColor.getValues();
        std::vector<float> transparencies;
        transparencies.resize(static_cast<int>(colors.size()));
        for (int i = 0; i < static_cast<int>(colors.size()); i++) {
            transparencies[i] = colors[i].transparency();
            colors[i].a = 1.0F;
        }
        ShapeAppearance.setDiffuseColors(colors);
        ShapeAppearance.setTransparencies(transparencies);
    }
    else if (prop == &ShapeAppearance) {
        setHighlightedFaces(ShapeAppearance);
        ViewProviderGeometryObject::onChanged(prop);
    }
    else if (prop == &Transparency) {
        const App::Material& Mat = ShapeAppearance[0];
        long value = Base::toPercent(Mat.transparency);
        if (value != Transparency.getValue()) {
            float trans = Base::fromPercent(Transparency.getValue());
            ShapeAppearance.setTransparency(trans);
        }
    }
    else if (prop == &Lighting) {
        if (Lighting.getValue() == 0) {
            pShapeHints->vertexOrdering = SoShapeHints::UNKNOWN_ORDERING;
        }
        else {
            pShapeHints->vertexOrdering = SoShapeHints::COUNTERCLOCKWISE;
        }
    }
    else if (prop == &DrawStyle) {
        if (DrawStyle.getValue() == 0) {
            pcLineStyle->linePattern = 0xffff;
        }
        else if (DrawStyle.getValue() == 1) {
            pcLineStyle->linePattern = 0xf00f;
        }
        else if (DrawStyle.getValue() == 2) {
            pcLineStyle->linePattern = 0x0f0f;
        }
        else {
            pcLineStyle->linePattern = 0xff88;
        }
    }
    else if (prop == &ShowPlacement) {
        pcPlacement->whichChild = (ShowPlacement.getValue() && Visibility.getValue())
            ? SO_SWITCH_ALL
            : SO_SWITCH_NONE;
    }
    else {
        // if the object was invisible and has been changed, recreate the visual
        if (prop == &Visibility && (isUpdateForced() || Visibility.getValue()) && VisualTouched) {
            updateVisual();
            // updateVisual() may not be triggered by any change (e.g.
            // triggered by an external object through forceUpdate()). And
            // since ShapeAppearance is not changed here either, do not falsely set
            // the document modified status
            Base::ObjectStatusLocker<App::Property::Status, App::Property> guard(
                App::Property::NoModify,
                &ShapeAppearance
            );
            // The material has to be checked again (#0001736)
            onChanged(&ShapeAppearance);
            onChanged(&ShowPlacement);
        }
    }

    ViewProviderGeometryObject::onChanged(prop);

    // FoamCAD BUG-3648: the base class writes Transparency into the face material as one value,
    // which drops per-face transparencies; and Transparency follows the first face's material, so
    // setting a per-face list whose Face1 differs from it made the whole body transparent or opaque.
    // Put the per-face values back.
    if (prop == &Transparency && pcFaceBind->value.getValue() == SoMaterialBinding::PER_PART) {
        setHighlightedFaces(ShapeAppearance);
    }
}

bool ViewProviderPartExt::allowOverride(const App::DocumentObject&) const
{
    // Many derived view providers still uses static_cast to get object
    // pointer, so check for exact type here.
    return is<ViewProviderPartExt>();
}

void ViewProviderPartExt::attach(App::DocumentObject* pcFeat)
{
    // call parent attach method
    ViewProviderGeometryObject::attach(pcFeat);

    // Workaround for #0000433, i.e. use SoSeparator instead of SoGroup
    auto* pcNormalRoot = new SoSeparator();
    pcNormalRoot->setName("NormalRoot");
    auto* pcFlatRoot = new SoSeparator();
    pcFlatRoot->setName("FlatRoot");
    auto* pcWireframeRoot = new SoSeparator();
    pcWireframeRoot->setName("WireframeRoot");
    auto* pcPointsRoot = new SoSeparator();
    pcPointsRoot->setName("PointsRoot");
    auto* wireframe = new SoSeparator();

    // Must turn off all intermediate render caching, and let pcRoot to handle
    // cache without interference.
    pcNormalRoot->renderCaching = pcFlatRoot->renderCaching = pcWireframeRoot->renderCaching
        = pcPointsRoot->renderCaching = wireframe->renderCaching = SoSeparator::OFF;

    pcNormalRoot->boundingBoxCaching = pcFlatRoot->boundingBoxCaching = pcWireframeRoot->boundingBoxCaching
        = pcPointsRoot->boundingBoxCaching = wireframe->boundingBoxCaching = SoSeparator::OFF;

    // Avoid any Z-buffer artifacts, so that the lines always appear on top of the faces
    // The correct order is Edges, Polygon offset, Faces.
    SoPolygonOffset* offset = new SoPolygonOffset();

    // wireframe node
    wireframe->setName("Edge");
    wireframe->addChild(pcLineBind);
    wireframe->addChild(pcLineMaterial);
    wireframe->addChild(pcLineStyle);
    wireframe->addChild(lineset);

    // normal viewing with edges and points
    pcNormalRoot->addChild(pcPointsRoot);
    pcNormalRoot->addChild(offset);
    pcNormalRoot->addChild(pcFlatRoot);
    pcNormalRoot->addChild(wireframe);

    // just faces with no edges or points
    pcFlatRoot->addChild(pShapeHints);
    pcFlatRoot->addChild(pcFaceBind);
    pcFlatRoot->addChild(texture.getAppearance());
    texture.setup(pcShapeMaterial);
    SoDrawStyle* pcFaceStyle = new SoDrawStyle();
    pcFaceStyle->setName("FaceStyle");
    pcFaceStyle->style = SoDrawStyle::FILLED;
    pcFlatRoot->addChild(pcFaceStyle);
    pcFlatRoot->addChild(norm);
    pcFlatRoot->addChild(normb);
    pcFlatRoot->addChild(faceset);

    // edges and points
    pcWireframeRoot->addChild(wireframe);
    pcWireframeRoot->addChild(pcPointsRoot);

    // normal viewing with edges and points
    pcPointsRoot->addChild(pcPointBind);
    pcPointsRoot->addChild(pcPointMaterial);
    pcPointsRoot->addChild(pcPointStyle);
    pcPointsRoot->addChild(nodeset);

    // Move 'coords' before the switch
    pcRoot->insertChild(coords, pcRoot->findChild(pcModeSwitch));

    // FoamCAD (PLAN-019 P4): unpickable while a new mesh is being built, so a click cannot resolve FaceN against
    // the previous shape's partIndex (see setStale)
    pcPickStyle = new SoPickStyle;
    pcRoot->insertChild(pcPickStyle, pcRoot->findChild(pcModeSwitch));

    // putting all together with the switch
    addDisplayMaskMode(pcNormalRoot, "Flat Lines");
    addDisplayMaskMode(pcFlatRoot, "Shaded");
    addDisplayMaskMode(pcWireframeRoot, "Wireframe");
    addDisplayMaskMode(pcPointsRoot, "Point");
}

void ViewProviderPartExt::setDisplayMode(const char* ModeName)
{
    if (strcmp("Flat Lines", ModeName) == 0) {
        setDisplayMaskMode("Flat Lines");
    }
    else if (strcmp("Shaded", ModeName) == 0) {
        setDisplayMaskMode("Shaded");
    }
    else if (strcmp("Wireframe", ModeName) == 0) {
        setDisplayMaskMode("Wireframe");
    }
    else if (strcmp("Points", ModeName) == 0) {
        setDisplayMaskMode("Point");
    }

    ViewProviderGeometryObject::setDisplayMode(ModeName);
}

std::vector<std::string> ViewProviderPartExt::getDisplayModes() const
{
    // get the modes of the father
    std::vector<std::string> StrList = ViewProviderGeometryObject::getDisplayModes();

    // add your own modes
    StrList.emplace_back("Flat Lines");
    StrList.emplace_back("Shaded");
    StrList.emplace_back("Wireframe");
    StrList.emplace_back("Points");

    return StrList;
}

std::string ViewProviderPartExt::getElement(const SoDetail* detail) const
{
    std::stringstream str;
    if (detail) {
        if (detail->getTypeId() == SoFaceDetail::getClassTypeId()) {
            const SoFaceDetail* face_detail = static_cast<const SoFaceDetail*>(detail);
            int face = face_detail->getPartIndex() + 1;
            str << "Face" << face;
        }
        else if (detail->getTypeId() == SoLineDetail::getClassTypeId()) {
            const SoLineDetail* line_detail = static_cast<const SoLineDetail*>(detail);
            int edge = line_detail->getLineIndex() + 1;
            str << "Edge" << edge;
        }
        else if (detail->getTypeId() == SoPointDetail::getClassTypeId()) {
            const SoPointDetail* point_detail = static_cast<const SoPointDetail*>(detail);
            int vertex = point_detail->getCoordinateIndex() - nodeset->startIndex.getValue() + 1;
            str << "Vertex" << vertex;
        }
    }

    return str.str();
}

SoDetail* ViewProviderPartExt::getDetail(const char* subelement) const
{
    // 1. Try standard string parsing (FaceN, EdgeN...)
    auto type = Part::TopoShape::getElementTypeAndIndex(subelement);
    std::string element = type.first;
    int index = type.second;

    // 2. Create the Coin3D Detail
    if (element == "Face") {
        SoFaceDetail* detail = new SoFaceDetail();
        detail->setPartIndex(index - 1);
        return detail;
    }
    else if (element == "Edge") {
        SoLineDetail* detail = new SoLineDetail();
        detail->setLineIndex(index - 1);
        return detail;
    }
    else if (element == "Vertex") {
        SoPointDetail* detail = new SoPointDetail();
        static_cast<SoPointDetail*>(detail)->setCoordinateIndex(
            index + nodeset->startIndex.getValue() - 1
        );
        return detail;
    }

    return nullptr;
}

std::vector<Base::Vector3d> ViewProviderPartExt::getModelPoints(const SoPickedPoint* pp) const
{
    try {
        std::vector<Base::Vector3d> pts;
        std::string element = this->getElement(pp->getDetail());
        const auto& shape = getRenderedShape();

        TopoDS_Shape subShape = shape.getSubShape(element.c_str());

        // get the point of the vertex directly
        if (subShape.ShapeType() == TopAbs_VERTEX) {
            const TopoDS_Vertex& v = TopoDS::Vertex(subShape);
            gp_Pnt p = BRep_Tool::Pnt(v);
            pts.emplace_back(p.X(), p.Y(), p.Z());
        }
        // get the nearest point on the edge
        else if (subShape.ShapeType() == TopAbs_EDGE) {
            const SbVec3f& vec = pp->getPoint();
            BRepBuilderAPI_MakeVertex mkVert(gp_Pnt(vec[0], vec[1], vec[2]));
            BRepExtrema_DistShapeShape distSS(subShape, mkVert.Vertex(), 0.1);
            if (distSS.NbSolution() > 0) {
                gp_Pnt p = distSS.PointOnShape1(1);
                pts.emplace_back(p.X(), p.Y(), p.Z());
            }
        }
        // get the nearest point on the face
        else if (subShape.ShapeType() == TopAbs_FACE) {
            const SbVec3f& vec = pp->getPoint();
            BRepBuilderAPI_MakeVertex mkVert(gp_Pnt(vec[0], vec[1], vec[2]));
            BRepExtrema_DistShapeShape distSS(subShape, mkVert.Vertex(), 0.1);
            if (distSS.NbSolution() > 0) {
                gp_Pnt p = distSS.PointOnShape1(1);
                pts.emplace_back(p.X(), p.Y(), p.Z());
            }
        }

        return pts;
    }
    catch (...) {
    }

    // if something went wrong returns an empty array
    return {};
}

std::vector<Base::Vector3d> ViewProviderPartExt::getSelectionShape(const char* /*Element*/) const
{
    return {};
}

void ViewProviderPartExt::setHighlightedFaces(const std::vector<App::Material>& materials)
{
    if (getObject() && getObject()->testStatus(App::ObjectStatus::TouchOnColorChange)) {
        getObject()->touch(true);
    }

    Gui::SoUpdateVBOAction action;
    action.apply(this->faceset);

    int size = static_cast<int>(materials.size());
    if (size > 1 && size == this->faceset->partIndex.getNum()) {
        pcFaceBind->value = SoMaterialBinding::PER_PART;
        texture.activateMaterial();

        pcShapeMaterial->diffuseColor.setNum(size);
        pcShapeMaterial->ambientColor.setNum(size);
        pcShapeMaterial->specularColor.setNum(size);
        pcShapeMaterial->emissiveColor.setNum(size);
        pcShapeMaterial->shininess.setNum(size);
        pcShapeMaterial->transparency.setNum(size);

        SbColor* dc = pcShapeMaterial->diffuseColor.startEditing();
        SbColor* ac = pcShapeMaterial->ambientColor.startEditing();
        SbColor* sc = pcShapeMaterial->specularColor.startEditing();
        SbColor* ec = pcShapeMaterial->emissiveColor.startEditing();
        float* sh = pcShapeMaterial->shininess.startEditing();
        float* tr = pcShapeMaterial->transparency.startEditing();

        for (int i = 0; i < size; i++) {
            dc[i].setValue(
                materials[i].diffuseColor.r,
                materials[i].diffuseColor.g,
                materials[i].diffuseColor.b
            );
            ac[i].setValue(
                materials[i].ambientColor.r,
                materials[i].ambientColor.g,
                materials[i].ambientColor.b
            );
            sc[i].setValue(
                materials[i].specularColor.r,
                materials[i].specularColor.g,
                materials[i].specularColor.b
            );
            ec[i].setValue(
                materials[i].emissiveColor.r,
                materials[i].emissiveColor.g,
                materials[i].emissiveColor.b
            );
            sh[i] = materials[i].shininess;
            tr[i] = materials[i].transparency;
        }

        pcShapeMaterial->diffuseColor.finishEditing();
        pcShapeMaterial->ambientColor.finishEditing();
        pcShapeMaterial->specularColor.finishEditing();
        pcShapeMaterial->emissiveColor.finishEditing();
        pcShapeMaterial->shininess.finishEditing();
        pcShapeMaterial->transparency.finishEditing();
    }
    else if (size == 1) {
        pcFaceBind->value = SoMaterialBinding::OVERALL;
        setCoinAppearance(materials[0]);
    }
}

void ViewProviderPartExt::setHighlightedFaces(const App::PropertyMaterialList& appearance)
{
    setHighlightedFaces(appearance.getValues());
}

std::map<std::string, Base::Color> ViewProviderPartExt::getElementColors(const char* element) const
{
    std::map<std::string, Base::Color> ret;

    if (!element || !element[0]) {
        auto color = ShapeAppearance.getDiffuseColor();
        color.setTransparency(ShapeAppearance.getTransparency());
        ret["Face"] = color;
        ret["Edge"] = LineColor.getValue();
        ret["Vertex"] = PointColor.getValue();
        return ret;
    }

    if (boost::starts_with(element, "Face")) {
        auto size = ShapeAppearance.getSize();
        if (element[4] == '*') {
            auto color = ShapeAppearance.getDiffuseColor();
            color.setTransparency(Base::fromPercent(Transparency.getValue()));
            bool singleColor = true;
            for (int i = 0; i < size; ++i) {
                auto color_i = ShapeAppearance.getDiffuseColor(i);
                color_i.setTransparency(ShapeAppearance.getTransparency(i));
                if (color_i != color) {
                    ret[std::string(element, 4) + std::to_string(i + 1)] = color_i;
                }
                singleColor = singleColor && color == color_i;
            }
            if (size > 0 && singleColor) {
                color = ShapeAppearance.getDiffuseColor(0);
                color.setTransparency(ShapeAppearance.getTransparency());
                ret.clear();
            }
            ret["Face"] = color;
        }
        else {
            int idx = atoi(element + 4);
            if (idx > 0 && idx <= size) {
                auto color_i = ShapeAppearance.getDiffuseColor(idx - 1);
                color_i.setTransparency(ShapeAppearance.getTransparency(idx - 1));
                ret[element] = color_i;
            }
            else {
                auto color_i = ShapeAppearance.getDiffuseColor();
                color_i.setTransparency(ShapeAppearance.getTransparency());
                ret[element] = color_i;
            }
            if (size == 1) {
                ret[element].setTransparency(ShapeAppearance.getTransparency());
            }
        }
    }
    else if (boost::starts_with(element, "Edge")) {
        auto size = LineColorArray.getSize();
        if (element[4] == '*') {
            auto color = LineColor.getValue();
            bool singleColor = true;
            for (int i = 0; i < size; ++i) {
                if (LineColorArray[i] != color) {
                    ret[std::string(element, 4) + std::to_string(i + 1)] = LineColorArray[i];
                }
                singleColor = singleColor && LineColorArray[0] == LineColorArray[i];
            }
            if (singleColor && size) {
                color = LineColorArray[0];
                ret.clear();
            }
            ret["Edge"] = color;
        }
        else {
            int idx = atoi(element + 4);
            if (idx > 0 && idx <= size) {
                ret[element] = LineColorArray[idx - 1];
            }
            else {
                ret[element] = LineColor.getValue();
            }
        }
    }
    else if (boost::starts_with(element, "Vertex")) {
        auto size = PointColorArray.getSize();
        if (element[5] == '*') {
            auto color = PointColor.getValue();
            bool singleColor = true;
            for (int i = 0; i < size; ++i) {
                if (PointColorArray[i] != color) {
                    ret[std::string(element, 5) + std::to_string(i + 1)] = PointColorArray[i];
                }
                singleColor = singleColor && PointColorArray[0] == PointColorArray[i];
            }
            if (singleColor && size) {
                color = PointColorArray[0];
                ret.clear();
            }
            ret["Vertex"] = color;
        }
        else {
            int idx = atoi(element + 5);
            if (idx > 0 && idx <= size) {
                ret[element] = PointColorArray[idx - 1];
            }
            else {
                ret[element] = PointColor.getValue();
            }
        }
    }
    return ret;
}

void ViewProviderPartExt::unsetHighlightedFaces()
{
    ShapeAppearance.touch();
    Transparency.touch();
}

void ViewProviderPartExt::setHighlightedEdges(const std::vector<Base::Color>& colors)
{
    if (getObject() && getObject()->testStatus(App::ObjectStatus::TouchOnColorChange)) {
        getObject()->touch(true);
    }
    int size = static_cast<int>(colors.size());
    if (size > 1) {
        // Although indexed lineset is used the material binding must be PER_FACE!
        pcLineBind->value = SoMaterialBinding::PER_FACE;
        const int32_t* cindices = this->lineset->coordIndex.getValues(0);
        int numindices = this->lineset->coordIndex.getNum();
        pcLineMaterial->diffuseColor.setNum(size);
        SbColor* ca = pcLineMaterial->diffuseColor.startEditing();
        int linecount = 0;

        for (int i = 0; i < numindices; ++i) {
            if (cindices[i] < 0) {
                ca[linecount].setValue(colors[linecount].r, colors[linecount].g, colors[linecount].b);
                linecount++;
                if (linecount >= size) {
                    break;
                }
            }
        }

        pcLineMaterial->diffuseColor.finishEditing();
    }
    else if (size == 1) {
        pcLineBind->value = SoMaterialBinding::OVERALL;
        pcLineMaterial->diffuseColor.setValue(colors[0].r, colors[0].g, colors[0].b);
    }
}

void ViewProviderPartExt::unsetHighlightedEdges()
{
    pcLineBind->value = SoMaterialBinding::OVERALL;
    LineMaterial.touch();
}

void ViewProviderPartExt::setHighlightedPoints(const std::vector<Base::Color>& colors)
{
    if (getObject() && getObject()->testStatus(App::ObjectStatus::TouchOnColorChange)) {
        getObject()->touch(true);
    }
    int size = static_cast<int>(colors.size());
    if (size > 1) {
        pcPointBind->value = SoMaterialBinding::PER_VERTEX;
        pcPointMaterial->diffuseColor.setNum(size);
        SbColor* ca = pcPointMaterial->diffuseColor.startEditing();
        for (int i = 0; i < size; ++i) {
            ca[i].setValue(colors[i].r, colors[i].g, colors[i].b);
        }
        pcPointMaterial->diffuseColor.finishEditing();
    }
    else if (size == 1) {
        pcPointBind->value = SoMaterialBinding::OVERALL;
        pcPointMaterial->diffuseColor.setValue(colors[0].r, colors[0].g, colors[0].b);
    }
}

void ViewProviderPartExt::unsetHighlightedPoints()
{
    PointColorArray.touch();
}

bool ViewProviderPartExt::loadParameter()
{
    bool changed = false;
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Part"
    );
    float deviation = hGrp->GetFloat("MeshDeviation", 0.2);
    float angularDeflection = hGrp->GetFloat("MeshAngularDeflection", 28.65);
    NormalsFromUV = hGrp->GetBool("NormalsFromUVNodes", NormalsFromUV);

    if (Deviation.getValue() != deviation) {
        Deviation.setValue(deviation);
        changed = true;
    }
    if (AngularDeflection.getValue() != angularDeflection) {
        AngularDeflection.setValue(angularDeflection);
    }

    return changed;
}

void ViewProviderPartExt::reload()
{
    if (loadParameter()) {
        updateVisual();
    }
}

void ViewProviderPartExt::updateData(const App::Property* prop)
{
    const char* propName = prop->getName();
    if (propName && (strcmp(propName, "Shape") == 0 || strstr(propName, "Touched"))) {
        // calculate the visual only if visible
        if (isUpdateForced() || Visibility.getValue()) {
            updateVisual();
        }
        else {
            VisualTouched = true;
        }

        if (!VisualTouched) {
            if (this->faceset->partIndex.getNum() > this->pcShapeMaterial->diffuseColor.getNum()) {
                this->pcFaceBind->value = SoMaterialBinding::OVERALL;
            }
        }
    }
    Gui::ViewProviderGeometryObject::updateData(prop);
}

void ViewProviderPartExt::startRestoring()
{
    Gui::ViewProviderGeometryObject::startRestoring();
}

void ViewProviderPartExt::finishRestoring()
{
    // The ShapeAppearance property is restored after DiffuseColor
    // and currently sets a single color.
    // In case DiffuseColor has defined multiple colors they will
    // be passed to the scene graph now.
    if (_diffuseColor.getSize() > 1) {
        onChanged(&_diffuseColor);
    }
    Gui::ViewProviderGeometryObject::finishRestoring();
}

void ViewProviderPartExt::setupContextMenu(QMenu* menu, QObject* receiver, const char* member)
{
    QIcon iconObject = mergeGreyableOverlayIcons(Gui::BitmapFactory().pixmap("Part_ColorFace.svg"));
    Gui::ViewProviderGeometryObject::setupContextMenu(menu, receiver, member);
    QAction* act = menu->addAction(iconObject, QObject::tr("Appearance per Face"), receiver, member);
    act->setData(QVariant((int)ViewProvider::Color));
}

bool ViewProviderPartExt::changeFaceAppearances()
{
    Gui::TaskView::TaskDialog* dlg = Gui::Control().activeDialog();
    if (dlg) {
        Gui::Control().showDialog(dlg);
        return false;
    }

    Gui::Selection().clearSelection();
    Gui::Control().showDialog(new TaskFaceAppearances(this));
    return true;
}

bool ViewProviderPartExt::setEdit(int ModNum)
{
    if (ModNum == ViewProvider::Color) {
        // When double-clicking on the item for this pad the
        // object unsets and sets its edit mode without closing
        // the task panel
        return changeFaceAppearances();
    }
    else {
        return Gui::ViewProviderGeometryObject::setEdit(ModNum);
    }
}

void ViewProviderPartExt::unsetEdit(int ModNum)
{
    if (ModNum == ViewProvider::Color) {
        // Do nothing here
    }
    else {
        Gui::ViewProviderGeometryObject::unsetEdit(ModNum);
    }
}

void ViewProviderPartExt::setupCoinGeometry(
    TopoDS_Shape shape,
    SoCoordinate3* coords,
    SoBrepFaceSet* faceset,
    SoNormal* norm,
    SoBrepEdgeSet* lineset,
    SoBrepPointSet* nodeset,
    double deviation,
    double angularDeflection,
    bool normalsFromUV
)
{
    // FoamCAD (PLAN-019 P4): the synchronous path. The code that fills the arrays moved to Part::buildDisplayMesh
    // so a background thread can run it too; this meshes `shape` in place on the calling thread, as before.
    // FoamCAD BUG-3299: not while a detached writer serialises document shapes (it reads the same TShapes): then a
    // private copy is meshed, and the document shape gets no triangulation this time.
    std::shared_ptr<Part::DisplayMesh> mesh = Part::buildDisplayMesh(
        shape,
        displayParams(deviation, angularDeflection, normalsFromUV),
        Part::PropertyPartShape::detachedWriteRunning()
    );
    fillNodes(*mesh, coords, faceset, norm, lineset, nodeset);
}

void ViewProviderPartExt::setupCoinGeometry(
    TopoDS_Shape shape,
    SoFCShape* node,
    double deviation,
    double angularDeflection,
    bool normalsFromUV
)
{
    setupCoinGeometry(
        shape,
        node->coords,
        node->faceset,
        node->norm,
        node->lineset,
        node->nodeset,
        deviation,
        angularDeflection,
        normalsFromUV
    );
}


// FoamCAD (PLAN-019 P4): sets the pick style and the MeshStale property
void ViewProviderPartExt::setStale(bool stale)
{
    if (pcPickStyle) {
        const auto wanted = stale ? SoPickStyle::UNPICKABLE : SoPickStyle::SHAPE;
        if (pcPickStyle->style.getValue() != wanted) {
            pcPickStyle->style = wanted;
        }
    }
    if (MeshStale.getValue() != stale) {
        MeshStale.setValue(stale);
    }
}

// FoamCAD (PLAN-019 P4): forget the build in flight (and stop it)
void ViewProviderPartExt::cancelDisplayJob(bool keepStale)
{
    if (displayJob) {
        DisplayApplyQueue::instance().cancel(displayJob);
        displayJob.reset();
    }
    if (movingJob) {  // FoamCAD (BUG-4471)
        DisplayApplyQueue::instance().cancel(movingJob);
        movingJob.reset();
    }
    if (!keepStale) {
        setStale(false);
    }
}

// FoamCAD (PLAN-019 P4): the asynchronous path of updateVisual
void ViewProviderPartExt::requestDisplayMesh(const TopoDS_Shape& shape)
{
    const Part::DisplayMeshParams params
        = displayParams(Deviation.getValue(), AngularDeflection.getValue(), NormalsFromUV);
    if (displayJob && !displayJob->cancel.load() && displayJob->shape.IsEqual(shape)
        && displayJob->params == params) {
        return;  // that mesh is already on its way
    }
    cancelDisplayJob(true);  // a newer shape replaces the old build; the old picture stays meanwhile

    auto job = std::make_shared<DisplayJob>();
    job->vp = this;
    job->alive = meshAlive;
    job->shape = shape;
    // FoamCAD (D-B083-1): Part::Feature::getSubObject copies a placed shape whose only edge is a circle (an OCC
    // workaround), so the rendered shape is a new one at every call and never matched the job's: a Draft circle
    // opened from a file was never drawn. Such a job is matched by the Shape property it came from.
    if (!getRenderedShape().getShape().IsPartner(shape)) {
        if (auto feature = dynamic_cast<const Part::Feature*>(getObject())) {
            job->source = feature->Shape.getShape().getShape();
        }
    }
    job->params = params;
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Part"
    );
    job->deepCopy = hGrp->GetBool("DisplayDeepCopy", false);
    if (hGrp->GetBool("DisplayCopyOnGui", false)) {
        // Fallbacks for thread-safety trouble (PLAN-019 P4 risks R1/R2): copy the topology here, like the old
        // background path did, and/or copy the geometry too. Off by default.
        job->work = BRepBuilderAPI_Copy(shape, job->deepCopy ? Standard_True : Standard_False, Standard_False).Shape();
    }
    displayJob = job;
    setStale(true);
    DisplayApplyQueue::instance().request(job);
}

bool ViewProviderPartExt::applyDisplayJob(const std::shared_ptr<DisplayJob>& job)
{
    // FoamCAD (BUG-3061): a coarse preview is drawn only while the fine job it stands in for is still this view
    // provider's build in flight; once the fine mesh is drawn (or replaced by a newer build) it is dropped.
    const bool preview = job->preview;
    if (preview ? (!displayJob || job->previewOf.lock() != displayJob) : job != displayJob) {
        return false;
    }
    if (!job->built) {
        return false;
    }
    job->applyPending = false;
    if (job->applyPhase == 0) {
        // BUG-2226, turn 1 of 2: the clears only walk the scene (no array changes), so a render may run after them
        // and the old picture is still consistent. The fill and the material match follow in the next slice.
        const auto clearStart = std::chrono::steady_clock::now();
        Gui::SoUpdateVBOAction vboAction;
        vboAction.apply(this->faceset);
        Gui::SoSelectionElementAction clearSelection(Gui::SoSelectionElementAction::None);
        clearSelection.apply(this->faceset);
        clearSelection.apply(this->lineset);
        clearSelection.apply(this->nodeset);
        Gui::SoHighlightElementAction clearHighlight;
        clearHighlight.apply(this->faceset);
        clearHighlight.apply(this->lineset);
        clearHighlight.apply(this->nodeset);
        job->applyMs[0] = std::chrono::duration<double, std::milli>(
                              std::chrono::steady_clock::now() - clearStart).count();
        job->applyPhase = 1;
        job->applyPending = true;
        return true;
    }
    if (preview) {
        // FoamCAD (BUG-3061): the fine job stays in flight and the object stays stale; lastRenderedShape and
        // VisualTouched are left to the fine mesh. A shape changed meanwhile is the fine job's business too.
        if (!showsShapeOf(*job)) {
            return false;
        }
        fillNodes(*job->built, coords, faceset, norm, lineset, nodeset);
        setHighlightedFaces(ShapeAppearance.getValues());
        setHighlightedEdges(LineColorArray.getValues());
        setHighlightedPoints(PointColorArray.getValue());
        if (this->faceset->partIndex.getNum() > this->pcShapeMaterial->diffuseColor.getNum()) {
            this->pcFaceBind->value = SoMaterialBinding::OVERALL;
        }
        MeshGeneration.setValue(MeshGeneration.getValue() + 1);  // the nodes changed: face/edge indexes did too
        return true;
    }
    displayJob.reset();
    setStale(false);
    if (!showsShapeOf(*job)) {
        // The shape changed again while the object was hidden (updateData only marks it touched then): the next
        // updateVisual draws the new one.
        VisualTouched = true;
        return false;
    }

    const auto stageStart = std::chrono::steady_clock::now();
    auto stageMs = [&stageStart]() {
        return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - stageStart).count();
    };
    // (the selection and highlight clears ran in the previous turn, see applyPhase)

    // One GUI turn: no render can run between the arrays changing and the materials being matched to them
    fillNodes(*job->built, coords, faceset, norm, lineset, nodeset);
    lastRenderedShape = job->shape;
    VisualTouched = false;
    job->applyMs[1] = stageMs();

    // The material has to be checked again
    setHighlightedFaces(ShapeAppearance.getValues());
    setHighlightedEdges(LineColorArray.getValues());
    setHighlightedPoints(PointColorArray.getValue());
    // as updateData() does after updateVisual(): more parts than materials must not use PER_PART
    if (this->faceset->partIndex.getNum() > this->pcShapeMaterial->diffuseColor.getNum()) {
        this->pcFaceBind->value = SoMaterialBinding::OVERALL;
    }
    MeshGeneration.setValue(MeshGeneration.getValue() + 1);
    requestMovingMesh(job);
    job->applyMs[2] = stageMs();
    // The document's shape still gets the triangulations afterwards (tessellate reuse, STL export, section caps,
    // measure): DisplayApplyQueue adopts job->meshed in short slices once this returns.
    return true;
}

void ViewProviderPartExt::requestMovingMesh(const std::shared_ptr<DisplayJob>& fine)
{
    if (movingJob) {
        DisplayApplyQueue::instance().cancel(movingJob);
        movingJob.reset();
    }
    // not with Mod/Part/DisplayCopyOnGui (that fallback copies on the GUI thread, once per job)
    if (!fine->built || !fine->work.IsNull()) {
        return;
    }
    const long limit = App::GetApplication()
                           .GetParameterGroupByPath("User parameter:BaseApp/Preferences/Mod/Part")
                           ->GetInt("MovingMeshTriangles", 100000);
    if (limit <= 0 || fine->built->faceIndex.size() / 4 <= static_cast<size_t>(limit)) {
        return;
    }
    // From here on the face set reads the interactive mode, so the cache built at rest records it (see
    // SoBrepFaceSet::renderMoving); the coarser mesh itself is built on the pool and arrives in applyMovingMesh.
    faceset->setMovingMesh(nullptr, true);
    movingJob = DisplayApplyQueue::instance().requestMoving(fine);
}

bool ViewProviderPartExt::applyMovingMesh(const std::shared_ptr<DisplayJob>& job)
{
    if (job != movingJob) {
        return false;  // replaced or cancelled meanwhile; fillNodes cleared the face set for the new arrays
    }
    movingJob.reset();
    if (!job->built || !showsShapeOf(*job)) {
        faceset->setMovingMesh(nullptr);
        return false;
    }
    faceset->setMovingMesh(job->built, true);
    return true;
}

bool ViewProviderPartExt::showsShapeOf(const DisplayJob& job) const
{
    if (!job.source.IsNull()) {
        auto feature = dynamic_cast<const Part::Feature*>(getObject());
        return feature && feature->Shape.getShape().getShape().IsPartner(job.source);
    }
    return getRenderedShape().getShape().IsPartner(job.shape);
}

void ViewProviderPartExt::failDisplayJob(const std::shared_ptr<DisplayJob>& job)
{
    if (job == displayJob) {
        displayJob.reset();
        setStale(false);  // the previous picture stays; VisualTouched is still set, so the next change retries
    }
}

void ViewProviderPartExt::updateVisual()
{
    TopoDS_Shape shape = getRenderedShape().getShape();

    if (!VisualTouched && lastRenderedShape.IsPartner(shape)) {
        return;
    }

    // FoamCAD: meshing a shape with very large faces on the GUI thread freezes the window for seconds. When the
    // user parameter Mod/Part/BackgroundMeshFaces is > 0 and the shape has that many faces, build its mesh on a
    // background pool and draw it afterwards in one short GUI turn (PLAN-019 P4); the previous picture stays until
    // then. Default 0 keeps stock behaviour.
    int threshold = 0;
    double nodeThreshold = 0.0;
    if (!shape.IsNull()) {
        ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
            "User parameter:BaseApp/Preferences/Mod/Part");
        threshold = static_cast<int>(hGrp->GetInt("BackgroundMeshFaces", 0));
        // BUG-2624: few faces can still be a large mesh (one 60 m enclosure sphere under the 2 mm cap held the
        // GUI thread 63-70 s); above this estimated node count the mesh is built in the background too. The
        // estimate counts only faces whose size the 2 mm cap governs (PERF r8 mesh_calib: sphere r 5 m 3750 /
        // 0.19 s, 20 m 15000 / 1.8 s, 60 m 45000 / 11 s; under the angle cap 0), so any such face goes.
        nodeThreshold = static_cast<double>(hGrp->GetInt("BackgroundMeshNodes", 1000));
    }
    if (threshold > 0) {
        // FoamCAD BUG-4486: during a stepped open, restoring Visibility from GuiDocument.xml meshed each shape
        // here, one open slice per view provider (51-306 ms for one GuiDocument.xml slice). While the document
        // is half open every shape is meshed on the pool instead, whatever its size; the same mesh is drawn in
        // DisplayApplyQueue's budgeted slices.
        App::Document* doc = pcObject ? pcObject->getDocument() : nullptr;
        if (doc && doc->isRestoringStepped()) {
            requestDisplayMesh(shape);
            return;
        }
        TopTools_IndexedMapOfShape faceMap;
        TopExp::MapShapes(shape, TopAbs_FACE, faceMap);
        if (faceMap.Extent() >= threshold
            || (nodeThreshold > 0.0
                && Part::estimateDisplayMeshNodes(
                       shape,
                       displayParams(Deviation.getValue(), AngularDeflection.getValue(), NormalsFromUV)
                   ) >= nodeThreshold)) {
            requestDisplayMesh(shape);
            return;
        }
    }
    cancelDisplayJob();  // a small shape replaces whatever was being built

    Gui::SoUpdateVBOAction action;
    action.apply(this->faceset);

    // Clear selection
    Gui::SoSelectionElementAction saction(Gui::SoSelectionElementAction::None);
    saction.apply(this->faceset);
    saction.apply(this->lineset);
    saction.apply(this->nodeset);

    // Clear highlighting
    Gui::SoHighlightElementAction haction;
    haction.apply(this->faceset);
    haction.apply(this->lineset);
    haction.apply(this->nodeset);

    try {
        setupCoinGeometry(
            shape,
            coords,
            faceset,
            norm,
            lineset,
            nodeset,
            Deviation.getValue(),
            AngularDeflection.getValue(),
            NormalsFromUV
        );

        lastRenderedShape = shape;

        VisualTouched = false;
    }
    catch (const Standard_Failure& e) {
        FC_ERR(
            "Cannot compute Inventor representation for the shape of "
            << pcObject->getFullName() << ": " << e.GetMessageString()
        );
    }
    catch (...) {
        FC_ERR("Cannot compute Inventor representation for the shape of " << pcObject->getFullName());
    }

    // The material has to be checked again
    setHighlightedFaces(ShapeAppearance.getValues());
    setHighlightedEdges(LineColorArray.getValues());
    setHighlightedPoints(PointColorArray.getValue());
}

void ViewProviderPartExt::forceUpdate(bool enable)
{
    if (enable) {
        if (++forceUpdateCount == 1) {
            if (!isShow() && VisualTouched) {
                updateVisual();
            }
        }
    }
    else if (forceUpdateCount) {
        --forceUpdateCount;
    }
}


void ViewProviderPartExt::handleChangedPropertyName(
    Base::XMLReader& reader,
    const char* TypeName,
    const char* PropName
)
{
    if (strcmp(PropName, "DiffuseColor") == 0
        && strcmp(TypeName, App::PropertyColorList::getClassTypeId().getName()) == 0) {

        // PropertyColorLists are loaded asynchronously as they're stored in separate files
        _diffuseColor.Restore(reader);
    }
    else {
        Gui::ViewProviderGeometryObject::handleChangedPropertyName(reader, TypeName, PropName);
    }
}
