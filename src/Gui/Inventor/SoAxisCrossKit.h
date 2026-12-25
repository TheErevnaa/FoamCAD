/***************************************************************************
 *   Copyright (c) 2010 Werner Mayer <wmayer[at]users.sourceforge.net>     *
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

#ifndef GUI_SOSHAPESCALE_H
#define GUI_SOSHAPESCALE_H

#include <Inventor/fields/SoSFColor.h>
#include <Inventor/fields/SoSFFloat.h>
#include <Inventor/fields/SoSFString.h>
#include <Inventor/fields/SoSFVec3f.h>
#include <Inventor/nodekits/SoBaseKit.h>
#include <Inventor/nodes/SoShape.h>
#include <Inventor/nodes/SoTransformation.h>
#include <FCGlobal.h>


class SbViewport;
class SoState;
class SbColor;
class SbVec2s;

namespace Gui
{
/** Scales what follows so that one unit is \a scaleFactor pixels on the screen, wherever and in whatever view it is.
 * FoamCAD BUG-5036, BUG-5043 (a core change because the window never came to rest, or froze): the size used to be
 * written into the field of an SoScale while the scene was drawn. Each written size told every place that uses the
 * mark and asked for one more frame. Here each action works the size out of its own state and writes nothing.
 * A copy of an SoShapeScale keeps the size it had: its scaleFactor is not connected to its part "scale".
 * An .iv file holds no size (VRML and X3D files do): one read back has size 1 until a view draws it.
 */
class GuiExport SoScreenScale: public SoTransformation
{
    using inherited = SoTransformation;

    SO_NODE_HEADER(SoScreenScale);

public:
    SoScreenScale();
    static void initClass();

    SoSFFloat active;
    SoSFFloat scaleFactor;

protected:
    ~SoScreenScale() override;
    void doAction(SoAction* action) override;
    void GLRender(SoGLRenderAction* action) override;
    void callback(SoCallbackAction* action) override;
    void getBoundingBox(SoGetBoundingBoxAction* action) override;
    void getMatrix(SoGetMatrixAction* action) override;
    void getPrimitiveCount(SoGetPrimitiveCountAction* action) override;
    void pick(SoPickAction* action) override;

private:
    float sizeIn(SoState* state, float pixelRatio) const;
    float sizeFor(SoState* state) const;

    //! what a view last drew: for an action that meets no camera, and the pixel ratio for one that is not a drawing
    float drawnSize {1.0F};
    float drawnRatio;
};

class GuiExport SoShapeScale: public SoBaseKit
{
    using inherited = SoBaseKit;

    SO_KIT_HEADER(SoShapeScale);

    SO_KIT_CATALOG_ENTRY_HEADER(topSeparator);
    SO_KIT_CATALOG_ENTRY_HEADER(scale);
    SO_KIT_CATALOG_ENTRY_HEADER(shape);

public:
    SoShapeScale();
    static void initClass();

    SoSFFloat active;
    SoSFFloat scaleFactor;

protected:
    ~SoShapeScale() override;
};

class GuiExport SoAxisCrossKit: public SoBaseKit
{
    using inherited = SoBaseKit;

    SO_KIT_HEADER(SoAxisCrossKit);

    SO_KIT_CATALOG_ENTRY_HEADER(xAxis);
    SO_KIT_CATALOG_ENTRY_HEADER(xHead);
    SO_KIT_CATALOG_ENTRY_HEADER(yAxis);
    SO_KIT_CATALOG_ENTRY_HEADER(yHead);
    SO_KIT_CATALOG_ENTRY_HEADER(zAxis);
    SO_KIT_CATALOG_ENTRY_HEADER(zHead);

public:
    SoAxisCrossKit();

    // Overrides default method. All the parts are shapeKits,
    // so this node will not affect the state.
    SbBool affectsState() const override;
    void addWriteReference(SoOutput* out, SbBool isfromfield = false) override;
    void getBoundingBox(SoGetBoundingBoxAction* action) override;

    static void initClass();

private:
    // Constructor calls to build and set up parts.
    void createAxes();
    ~SoAxisCrossKit() override;
};

class GuiExport SoRegPoint: public SoShape
{
    using inherited = SoShape;

    SO_NODE_HEADER(SoRegPoint);

public:
    static void initClass();
    SoRegPoint();

    void notify(SoNotList* node) override;

    SoSFVec3f base;
    SoSFVec3f normal;
    SoSFFloat length;
    SoSFColor color;
    SoSFString text;

protected:
    ~SoRegPoint() override;
    void GLRender(SoGLRenderAction* action) override;
    void computeBBox(SoAction* action, SbBox3f& box, SbVec3f& center) override;
    void generatePrimitives(SoAction* action) override;

private:
    SoSeparator* root;
};

}  // namespace Gui

#endif  // GUI_SOSHAPESCALE_H
