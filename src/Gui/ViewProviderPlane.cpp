/***************************************************************************
 *   Copyright (c) 2012 Jürgen Riegel <juergen.riegel@web.de>              *
 *   Copyright (c) 2015 Alexander Golubev (Fat-Zer) <fatzer2@gmail.com>    *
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

#include <Inventor/nodes/SoAsciiText.h>
#include <Inventor/nodes/SoCoordinate3.h>
#include <Inventor/nodes/SoFaceSet.h>
#include <Inventor/nodes/SoIndexedLineSet.h>
#include <Inventor/nodes/SoMaterial.h>
#include <Inventor/nodes/SoPickStyle.h>
#include <Inventor/nodes/SoSeparator.h>
#include <Inventor/nodes/SoShapeHints.h>
#include <Inventor/nodes/SoTranslation.h>
#include <Inventor/nodes/SoSwitch.h>
#include <Inventor/SbColor.h>

#include <App/Application.h>
#include <App/Datums.h>
#include <App/Document.h>
#include <App/PropertyStandard.h>
#include <Base/Color.h>
#include <Gui/ViewParams.h>

#include "ViewProviderPlane.h"
#include "Inventor/SoAxisCrossKit.h"
#include "ViewProviderCoordinateSystem.h"

#include <Utilities.h>
#include <Base/Tools.h>
#include <Inventor/SoPickedPoint.h>
#include <Inventor/events/SoEvent.h>
#include <Inventor/nodes/SoFontStyle.h>


using namespace Gui;

PROPERTY_SOURCE(Gui::ViewProviderPlane, Gui::ViewProviderDatum)


ViewProviderPlane::ViewProviderPlane()
    : SelectionObserver(true)
{
    sPixmap = "Std_Plane";
    lineThickness = 1.0;

    pLabel = new SoAsciiText();
}

ViewProviderPlane::~ViewProviderPlane() = default;

void ViewProviderPlane::attach(App::DocumentObject* obj)
{
    ViewProviderDatum::attach(obj);

    std::string role = getRole();

    SoSeparator* sep = getDatumRoot();

    // Setup colors
    // Can't use transparency because of upstream issue #18395
    // When this issue is fixed then we can use the below and remove the material here
    // and faceSeparator...
    // ShapeAppearance.setTransparency(0.8);
    auto material = new SoMaterial();
    material->transparency.setValue(0.85f);
    pMaterial = material;

    if (!role.empty()) {
        ShapeAppearance.setDiffuseColor(getColor(role));
    }

    SbColor color = ShapeAppearance.getDiffuseColor().asValue<SbColor>();
    material->ambientColor.setValue(color);
    material->diffuseColor.setValue(color);

    auto ps = new SoPickStyle();
    ps->style.setValue(SoPickStyle::SHAPE_ON_TOP);

    pCoords = new SoCoordinate3();
    sep->addChild(pCoords);
    sep->addChild(material);
    sep->addChild(ps);

    auto lineSeparator = new SoSeparator();
    auto pLines = new SoIndexedLineSet();
    static const int32_t lines[6] = {0, 1, 2, 3, 0, -1};
    pLines->coordIndex.setNum(6);
    pLines->coordIndex.setValues(0, 6, lines);

    lineSeparator->addChild(pLines);
    sep->addChild(lineSeparator);

    // add semi transparent face
    auto faceSeparator = new SoSeparator();
    sep->addChild(faceSeparator);

    // disable backface culling and render with two-sided lighting
    auto shapeHints = new SoShapeHints();
    shapeHints->vertexOrdering = SoShapeHints::COUNTERCLOCKWISE;
    shapeHints->shapeType = SoShapeHints::UNKNOWN_SHAPE_TYPE;
    faceSeparator->addChild(shapeHints);

    auto faceSet = new SoFaceSet();
    auto vertexProperty = new SoVertexProperty();
    vertexProperty->vertex.connectFrom(&pCoords->point);
    faceSet->vertexProperty.setValue(vertexProperty);
    faceSeparator->addChild(faceSet);

    pTextTranslation = new SoTranslation();
    sep->addChild(pTextTranslation);

    pLabel->string.setValue(getLabelText(role).c_str());
    pLabel->justification = SoAsciiText::RIGHT;
    labelSwitch = new SoSwitch();
    setLabelVisibility(false);

    auto font = new SoFontStyle();
    font->size = 10.0;
    font->style = SoFontStyle::BOLD;
    font->family = SoFontStyle::SANS;

    auto labelMaterial = static_cast<SoMaterial*>(material->copy());
    labelMaterial->transparency = 0.0;

    labelSwitch->addChild(font);
    labelSwitch->addChild(labelMaterial);
    labelSwitch->addChild(pTextTranslation);
    labelSwitch->addChild(pLabel);

    updatePlaneSize();

    sep->addChild(labelSwitch);

    handlers.addDelayedHandler(
        ViewParams::instance()->getHandle(),
        {"DatumLineSize", "DatumScale"},
        [this](ParameterGrp::handle) { updatePlaneSize(); }
    );

    updatePlaneSize();
}

void ViewProviderPlane::setLabelVisibility(bool val)
{
    labelSwitch->whichChild = val ? SO_SWITCH_ALL : SO_SWITCH_NONE;
}

void ViewProviderPlane::onSelectionChanged(const SelectionChanges& msg)
{
    bool isSelectedOrHoveredBefore = isSelected || isHovered;

    if (msg.Type == Gui::SelectionChanges::ClrSelection) {
        isSelected = false;
    }

    auto obj = getObject();
    if (!obj) {
        return;
    }
    auto doc = obj->getDocument();
    if (!doc) {
        return;
    }
    const char* nameInDoc = getObject()->getNameInDocument();

    if (nameInDoc && strcmp(msg.pDocName, doc->getName()) == 0
        && strcmp(msg.pObjectName, nameInDoc) == 0) {
        isSelected = Gui::Selection().isSelected(getObject());
        isHovered = Gui::Selection().getPreselection().Object.getSubObject() == getObject()
            || Gui::Selection().getPreselection().Object.getObject() == getObject();
    }

    bool isSelectedOrHovered = isSelected || isHovered;

    if (isSelectedOrHoveredBefore != isSelectedOrHovered) {
        updatePlaneSize();
    }
}

// FoamCAD (BUG-4707): a stock plane is one square of the preference size about its own origin, at a constant size on
// screen (soScale). A plane made on a face has its origin wherever the face's surface has it and was drawn there, a
// small faint square off the face. A plane that carries DisplayExtents (a float list: centre x, centre y, half width,
// half height, in millimetres in the plane's own frame) is drawn as that rectangle in model units, in the colour of a
// PartDesign datum plane. The module that makes the plane writes the property; no other plane changes.
bool ViewProviderPlane::displayExtents(float& cx, float& cy, float& hx, float& hy) const
{
    auto prop = dynamic_cast<App::PropertyFloatList*>(pcObject->getPropertyByName("DisplayExtents"));
    if (!prop || prop->getSize() != 4) {
        return false;
    }
    const std::vector<double>& values = prop->getValues();
    cx = static_cast<float>(values[0]);
    cy = static_cast<float>(values[1]);
    hx = static_cast<float>(values[2]);
    hy = static_cast<float>(values[3]);
    return hx > 0.0F && hy > 0.0F;
}

void ViewProviderPlane::updateData(const App::Property* prop)
{
    ViewProviderDatum::updateData(prop);
    if (pCoords && prop && prop->getName() && strcmp(prop->getName(), "DisplayExtents") == 0) {
        updatePlaneSize();
    }
}

void ViewProviderPlane::finishRestoring()
{
    ViewProviderDatum::finishRestoring();
    if (pCoords) {
        updatePlaneSize();  // DisplayExtents is read from the file after attach()
    }
}

void ViewProviderPlane::updatePlaneSize()
{
    if (!pcObject->isAttachedToDocument()) {
        return;
    }

    float cx = 0.0F;
    float cy = 0.0F;
    float hx = 0.0F;
    float hy = 0.0F;
    const bool extents = displayExtents(cx, cy, hx, hy);
    if (soScale->active.getValue() != (extents ? 0.0F : 1.0F)) {
        soScale->active = extents ? 0.0F : 1.0F;
    }
    if (extents) {
        const unsigned long packed = App::GetApplication()
                                         .GetParameterGroupByPath(
                                             "User parameter:BaseApp/Preferences/Mod/PartDesign"
                                         )
                                         ->GetUnsigned("DefaultDatumColor", 0xFFD70099);
        const Base::Color datum(static_cast<uint32_t>(packed));
        const SbColor color(datum.r, datum.g, datum.b);
        pMaterial->ambientColor.setValue(color);
        pMaterial->diffuseColor.setValue(color);
        pMaterial->transparency.setValue(datum.a);

        const SbVec3f verts[4] = {
            SbVec3f(cx + hx, cy + hy, 0),
            SbVec3f(cx + hx, cy - hy, 0),
            SbVec3f(cx - hx, cy - hy, 0),
            SbVec3f(cx - hx, cy + hy, 0),
        };
        pTextTranslation->translation.setValue(SbVec3f(cx + hx / 2 - 2, cy + hy / 2 - 6, 0));  // NOLINT
        pCoords->point.setNum(4);
        pCoords->point.setValues(0, 4, verts);
        return;
    }

    const auto params = ViewParams::instance();

    const float size = params->getDatumPlaneSize() * Base::fromPercent(params->getDatumScale());
    const float offset = 8.0F;

    SbVec3f verts[4];

    bool isSelectedOrHovered = isSelected || isHovered;

    if (!getRole().empty() && !isSelectedOrHovered) {
        verts[0] = SbVec3f(size, size, 0);
        verts[1] = SbVec3f(size, offset, 0);
        verts[2] = SbVec3f(offset, offset, 0);
        verts[3] = SbVec3f(offset, size, 0);
    }
    else {
        verts[0] = SbVec3f(size, size, 0);
        verts[1] = SbVec3f(size, -size, 0);
        verts[2] = SbVec3f(-size, -size, 0);
        verts[3] = SbVec3f(-size, size, 0);
    }

    pTextTranslation->translation.setValue(verts[0] / 2 - SbVec3f(2, 6, 0));  // NOLINT
    pCoords->point.setNum(4);
    pCoords->point.setValues(0, 4, verts);
}

unsigned long ViewProviderPlane::getColor(const std::string& role) const
{
    auto planesRoles = App::LocalCoordinateSystem::PlaneRoles;
    if (role == planesRoles[0]) {
        return ViewParams::instance()->getAxisZColor();  // XY-plane
    }
    else if (role == planesRoles[1]) {
        return ViewParams::instance()->getAxisYColor();  // XZ-plane
    }
    else if (role == planesRoles[2]) {
        return ViewParams::instance()->getAxisXColor();  // YZ-plane
    }
    return 0;
}

std::string ViewProviderPlane::getLabelText(const std::string& role) const
{
    auto planesRoles = App::LocalCoordinateSystem::PlaneRoles;
    if (role == planesRoles[0]) {
        return "XY";
    }
    else if (role == planesRoles[1]) {
        return "XZ";
    }
    else if (role == planesRoles[2]) {
        return "YZ";
    }
    return getObject()->getNameInDocument();
}

std::string ViewProviderPlane::getRole() const
{
    // Note: Role property of App::Plane is not set yet when attaching.
    const char* name = pcObject->getNameInDocument();
    if (!name) {
        return "";
    }

    auto planesRoles = App::LocalCoordinateSystem::PlaneRoles;
    if (strncmp(name, planesRoles[0], strlen(planesRoles[0])) == 0) {
        return planesRoles[0];
    }
    else if (strncmp(name, planesRoles[1], strlen(planesRoles[1])) == 0) {
        return planesRoles[1];
    }
    else if (strncmp(name, planesRoles[2], strlen(planesRoles[2])) == 0) {
        return planesRoles[2];
    }

    return "";
}
