// SPDX-License-Identifier: LGPL-2.1-or-later
/***************************************************************************
 *   Copyright (c) 2005 Jürgen Riegel <juergen.riegel@web.de>              *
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

#ifdef FC_OS_WIN32
# include <windows.h>
#endif
#ifdef FC_OS_MACOSX
# include <OpenGL/gl.h>
#else
# include <GL/gl.h>
#endif

#include <Inventor/SoFullPath.h>
#include <Inventor/actions/SoCallbackAction.h>
#include <Inventor/actions/SoSearchAction.h>
#include <Inventor/actions/SoGetBoundingBoxAction.h>
#include <Inventor/elements/SoComplexityElement.h>
#include <Inventor/elements/SoComplexityTypeElement.h>
#include <Inventor/elements/SoCoordinateElement.h>
#include <Inventor/elements/SoFontNameElement.h>
#include <Inventor/elements/SoFontSizeElement.h>
#include <Inventor/elements/SoModelMatrixElement.h>
#include <Inventor/elements/SoProfileCoordinateElement.h>
#include <Inventor/elements/SoProfileElement.h>
#include <Inventor/elements/SoProjectionMatrixElement.h>
#include <Inventor/elements/SoShapeStyleElement.h>
#include <Inventor/elements/SoSwitchElement.h>
#include <Inventor/elements/SoUnitsElement.h>
#include <Inventor/elements/SoViewingMatrixElement.h>
#include <Inventor/elements/SoViewportRegionElement.h>
#include <Inventor/elements/SoViewVolumeElement.h>
#include <Inventor/annex/FXViz/nodes/SoShadowGroup.h>
#include <Inventor/nodes/SoBaseColor.h>
#include <Inventor/nodes/SoCallback.h>
#include <Inventor/nodes/SoCamera.h>
#include <Inventor/nodes/SoComplexity.h>
#include <Inventor/nodes/SoCoordinate3.h>
#include <Inventor/nodes/SoCoordinate4.h>
#include <Inventor/nodes/SoCube.h>
#include <Inventor/nodes/SoDrawStyle.h>
#include <Inventor/nodes/SoFont.h>
#include <Inventor/nodes/SoIndexedLineSet.h>
#include <Inventor/nodes/SoIndexedFaceSet.h>
#include <Inventor/nodes/SoLightModel.h>
#include <Inventor/nodes/SoMatrixTransform.h>
#include <Inventor/nodes/SoPointSet.h>
#include <Inventor/nodes/SoProfile.h>
#include <Inventor/nodes/SoProfileCoordinate2.h>
#include <Inventor/nodes/SoProfileCoordinate3.h>
#include <Inventor/nodes/SoSeparator.h>
#include <Inventor/nodes/SoShapeHints.h>
#include <Inventor/nodes/SoSwitch.h>
#include <Inventor/nodes/SoTransformation.h>


#include "SoFCSelectionAction.h"
#include "SoFCSelection.h"


using namespace Gui;


SO_ACTION_SOURCE(SoFCPreselectionAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCPreselectionAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCPreselectionAction, SoAction);

    SO_ENABLE(SoFCPreselectionAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCPreselectionAction, SoModelMatrixElement);
    SO_ENABLE(SoFCPreselectionAction, SoShapeStyleElement);
    SO_ENABLE(SoFCPreselectionAction, SoComplexityElement);
    SO_ENABLE(SoFCPreselectionAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCPreselectionAction, SoCoordinateElement);
    SO_ENABLE(SoFCPreselectionAction, SoFontNameElement);
    SO_ENABLE(SoFCPreselectionAction, SoFontSizeElement);
    SO_ENABLE(SoFCPreselectionAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCPreselectionAction, SoProfileElement);
    SO_ENABLE(SoFCPreselectionAction, SoSwitchElement);
    SO_ENABLE(SoFCPreselectionAction, SoUnitsElement);
    SO_ENABLE(SoFCPreselectionAction, SoViewVolumeElement);
    SO_ENABLE(SoFCPreselectionAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCPreselectionAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);

    SO_ACTION_ADD_METHOD(SoIndexedLineSet, callDoAction);
    SO_ACTION_ADD_METHOD(SoIndexedFaceSet, callDoAction);
    SO_ACTION_ADD_METHOD(SoPointSet, callDoAction);
}

void SoFCPreselectionAction::finish()
{
    atexit_cleanup();
}


SoFCPreselectionAction::SoFCPreselectionAction(const SelectionChanges& SelCh)
    : SelChange(SelCh)
{
    SO_ACTION_CONSTRUCTOR(SoFCPreselectionAction);
}


SoFCPreselectionAction::~SoFCPreselectionAction() = default;


void SoFCPreselectionAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCPreselectionAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoFCSelectionAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCSelectionAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCSelectionAction, SoAction);

    SO_ENABLE(SoFCSelectionAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCSelectionAction, SoModelMatrixElement);
    SO_ENABLE(SoFCSelectionAction, SoShapeStyleElement);
    SO_ENABLE(SoFCSelectionAction, SoComplexityElement);
    SO_ENABLE(SoFCSelectionAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCSelectionAction, SoCoordinateElement);
    SO_ENABLE(SoFCSelectionAction, SoFontNameElement);
    SO_ENABLE(SoFCSelectionAction, SoFontSizeElement);
    SO_ENABLE(SoFCSelectionAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCSelectionAction, SoProfileElement);
    SO_ENABLE(SoFCSelectionAction, SoSwitchElement);
    SO_ENABLE(SoFCSelectionAction, SoUnitsElement);
    SO_ENABLE(SoFCSelectionAction, SoViewVolumeElement);
    SO_ENABLE(SoFCSelectionAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCSelectionAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);

    SO_ACTION_ADD_METHOD(SoIndexedLineSet, callDoAction);
    SO_ACTION_ADD_METHOD(SoIndexedFaceSet, callDoAction);
    SO_ACTION_ADD_METHOD(SoPointSet, callDoAction);
}

void SoFCSelectionAction::finish()
{
    atexit_cleanup();
}


SoFCSelectionAction::SoFCSelectionAction(const SelectionChanges& SelCh)
    : SelChange(SelCh)
{
    SO_ACTION_CONSTRUCTOR(SoFCSelectionAction);
}


SoFCSelectionAction::~SoFCSelectionAction() = default;


void SoFCSelectionAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCSelectionAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoFCEnableSelectionAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCEnableSelectionAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCEnableSelectionAction, SoAction);

    SO_ENABLE(SoFCEnableSelectionAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCEnableSelectionAction, SoModelMatrixElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoShapeStyleElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoComplexityElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoCoordinateElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoFontNameElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoFontSizeElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoProfileElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoSwitchElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoUnitsElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoViewVolumeElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCEnableSelectionAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

void SoFCEnableSelectionAction::finish()
{
    atexit_cleanup();
}


SoFCEnableSelectionAction::SoFCEnableSelectionAction(const SbBool& sel)
    : enabled(sel)
{
    SO_ACTION_CONSTRUCTOR(SoFCEnableSelectionAction);
}


SoFCEnableSelectionAction::~SoFCEnableSelectionAction() = default;


void SoFCEnableSelectionAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCEnableSelectionAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoFCEnablePreselectionAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCEnablePreselectionAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCEnablePreselectionAction, SoAction);

    SO_ENABLE(SoFCEnablePreselectionAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCEnablePreselectionAction, SoModelMatrixElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoShapeStyleElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoComplexityElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoCoordinateElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoFontNameElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoFontSizeElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoProfileElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoSwitchElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoUnitsElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoViewVolumeElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCEnablePreselectionAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

void SoFCEnablePreselectionAction::finish()
{
    atexit_cleanup();
}


SoFCEnablePreselectionAction::SoFCEnablePreselectionAction(const SbBool& sel)
    : enabled(sel)
{
    SO_ACTION_CONSTRUCTOR(SoFCEnablePreselectionAction);
}


SoFCEnablePreselectionAction::~SoFCEnablePreselectionAction() = default;


void SoFCEnablePreselectionAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCEnablePreselectionAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoFCSelectionColorAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCSelectionColorAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCSelectionColorAction, SoAction);

    SO_ENABLE(SoFCSelectionColorAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCSelectionColorAction, SoModelMatrixElement);
    SO_ENABLE(SoFCSelectionColorAction, SoShapeStyleElement);
    SO_ENABLE(SoFCSelectionColorAction, SoComplexityElement);
    SO_ENABLE(SoFCSelectionColorAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCSelectionColorAction, SoCoordinateElement);
    SO_ENABLE(SoFCSelectionColorAction, SoFontNameElement);
    SO_ENABLE(SoFCSelectionColorAction, SoFontSizeElement);
    SO_ENABLE(SoFCSelectionColorAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCSelectionColorAction, SoProfileElement);
    SO_ENABLE(SoFCSelectionColorAction, SoSwitchElement);
    SO_ENABLE(SoFCSelectionColorAction, SoUnitsElement);
    SO_ENABLE(SoFCSelectionColorAction, SoViewVolumeElement);
    SO_ENABLE(SoFCSelectionColorAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCSelectionColorAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

void SoFCSelectionColorAction::finish()
{
    atexit_cleanup();
}


SoFCSelectionColorAction::SoFCSelectionColorAction(const SoSFColor& col)
    : selectionColor(col)
{
    SO_ACTION_CONSTRUCTOR(SoFCSelectionColorAction);
}


SoFCSelectionColorAction::~SoFCSelectionColorAction() = default;


void SoFCSelectionColorAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCSelectionColorAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoFCHighlightColorAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCHighlightColorAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCHighlightColorAction, SoAction);

    SO_ENABLE(SoFCHighlightColorAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCHighlightColorAction, SoModelMatrixElement);
    SO_ENABLE(SoFCHighlightColorAction, SoShapeStyleElement);
    SO_ENABLE(SoFCHighlightColorAction, SoComplexityElement);
    SO_ENABLE(SoFCHighlightColorAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCHighlightColorAction, SoCoordinateElement);
    SO_ENABLE(SoFCHighlightColorAction, SoFontNameElement);
    SO_ENABLE(SoFCHighlightColorAction, SoFontSizeElement);
    SO_ENABLE(SoFCHighlightColorAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCHighlightColorAction, SoProfileElement);
    SO_ENABLE(SoFCHighlightColorAction, SoSwitchElement);
    SO_ENABLE(SoFCHighlightColorAction, SoUnitsElement);
    SO_ENABLE(SoFCHighlightColorAction, SoViewVolumeElement);
    SO_ENABLE(SoFCHighlightColorAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCHighlightColorAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

void SoFCHighlightColorAction::finish()
{
    atexit_cleanup();
}


SoFCHighlightColorAction::SoFCHighlightColorAction(const SoSFColor& col)
    : highlightColor(col)
{
    SO_ACTION_CONSTRUCTOR(SoFCHighlightColorAction);
}


SoFCHighlightColorAction::~SoFCHighlightColorAction() = default;


void SoFCHighlightColorAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCHighlightColorAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoFCDocumentAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCDocumentAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCDocumentAction, SoAction);

    SO_ENABLE(SoFCDocumentAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCDocumentAction, SoModelMatrixElement);
    SO_ENABLE(SoFCDocumentAction, SoShapeStyleElement);
    SO_ENABLE(SoFCDocumentAction, SoComplexityElement);
    SO_ENABLE(SoFCDocumentAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCDocumentAction, SoCoordinateElement);
    SO_ENABLE(SoFCDocumentAction, SoFontNameElement);
    SO_ENABLE(SoFCDocumentAction, SoFontSizeElement);
    SO_ENABLE(SoFCDocumentAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCDocumentAction, SoProfileElement);
    SO_ENABLE(SoFCDocumentAction, SoSwitchElement);
    SO_ENABLE(SoFCDocumentAction, SoUnitsElement);
    SO_ENABLE(SoFCDocumentAction, SoViewVolumeElement);
    SO_ENABLE(SoFCDocumentAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCDocumentAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

void SoFCDocumentAction::finish()
{
    atexit_cleanup();
}


SoFCDocumentAction::SoFCDocumentAction(const SoSFString& docName)
    : documentName(docName)
{
    SO_ACTION_CONSTRUCTOR(SoFCDocumentAction);
}


SoFCDocumentAction::~SoFCDocumentAction() = default;


void SoFCDocumentAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCDocumentAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}


// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoFCDocumentObjectAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoFCDocumentObjectAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoFCDocumentObjectAction, SoAction);

    SO_ENABLE(SoFCDocumentObjectAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoFCDocumentObjectAction, SoModelMatrixElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoShapeStyleElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoComplexityElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoComplexityTypeElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoCoordinateElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoFontNameElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoFontSizeElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoProfileCoordinateElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoProfileElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoSwitchElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoUnitsElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoViewVolumeElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoViewingMatrixElement);
    SO_ENABLE(SoFCDocumentObjectAction, SoViewportRegionElement);

    SO_ACTION_ADD_METHOD(SoCallback, callDoAction);
    SO_ACTION_ADD_METHOD(SoComplexity, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoFont, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfile, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate2, callDoAction);
    SO_ACTION_ADD_METHOD(SoProfileCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoTransformation, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

void SoFCDocumentObjectAction::finish()
{
    atexit_cleanup();
}

SoFCDocumentObjectAction::SoFCDocumentObjectAction()
{
    SO_ACTION_CONSTRUCTOR(SoFCDocumentObjectAction);
}

SoFCDocumentObjectAction::~SoFCDocumentObjectAction() = default;

void SoFCDocumentObjectAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoFCDocumentObjectAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

void SoFCDocumentObjectAction::setHandled()
{
    this->_handled = true;
}

SbBool SoFCDocumentObjectAction::isHandled() const
{
    return this->_handled;
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoGLSelectAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoGLSelectAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoGLSelectAction, SoAction);

    SO_ENABLE(SoGLSelectAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoGLSelectAction, SoModelMatrixElement);
    SO_ENABLE(SoGLSelectAction, SoProjectionMatrixElement);
    SO_ENABLE(SoGLSelectAction, SoCoordinateElement);
    SO_ENABLE(SoGLSelectAction, SoViewVolumeElement);
    SO_ENABLE(SoGLSelectAction, SoViewingMatrixElement);
    SO_ENABLE(SoGLSelectAction, SoViewportRegionElement);

    SO_ACTION_ADD_METHOD(SoCamera, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);
    SO_ACTION_ADD_METHOD(SoShape, callDoAction);
    SO_ACTION_ADD_METHOD(SoIndexedFaceSet, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

SoGLSelectAction::SoGLSelectAction(const SbViewportRegion& region, const SbViewportRegion& select)
    : vpregion(region)
    , vpselect(select)
{
    SO_ACTION_CONSTRUCTOR(SoGLSelectAction);
}

SoGLSelectAction::~SoGLSelectAction() = default;

const SbViewportRegion& SoGLSelectAction::getViewportRegion() const
{
    return this->vpselect;
}

void SoGLSelectAction::beginTraversal(SoNode* node)
{
    SoViewportRegionElement::set(this->getState(), this->vpregion);
    traverse(node);
}

void SoGLSelectAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

void SoGLSelectAction::setHandled()
{
    this->_handled = true;
}

SbBool SoGLSelectAction::isHandled() const
{
    return this->_handled;
}

// ---------------------------------------------------------------

SO_ACTION_SOURCE(SoVisibleFaceAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoVisibleFaceAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoVisibleFaceAction, SoAction);

    SO_ENABLE(SoVisibleFaceAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoVisibleFaceAction, SoModelMatrixElement);
    SO_ENABLE(SoVisibleFaceAction, SoProjectionMatrixElement);
    SO_ENABLE(SoVisibleFaceAction, SoCoordinateElement);
    SO_ENABLE(SoVisibleFaceAction, SoViewVolumeElement);
    SO_ENABLE(SoVisibleFaceAction, SoViewingMatrixElement);
    SO_ENABLE(SoVisibleFaceAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCamera, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);
    SO_ACTION_ADD_METHOD(SoShape, callDoAction);
    SO_ACTION_ADD_METHOD(SoIndexedFaceSet, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

SoVisibleFaceAction::SoVisibleFaceAction()
{
    SO_ACTION_CONSTRUCTOR(SoVisibleFaceAction);
}

SoVisibleFaceAction::~SoVisibleFaceAction() = default;

void SoVisibleFaceAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoVisibleFaceAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

void SoVisibleFaceAction::setHandled()
{
    this->_handled = true;
}

SbBool SoVisibleFaceAction::isHandled() const
{
    return this->_handled;
}

// ---------------------------------------------------------------


SO_ACTION_SOURCE(SoUpdateVBOAction)

/**
 * The order of the defined SO_ACTION_ADD_METHOD statements is very important. First the base
 * classes and afterwards subclasses of them must be listed, otherwise the registered methods
 * of subclasses will be overridden. For more details see the thread in the Coin3d forum
 * https://www.coin3d.org/pipermail/coin-discuss/2004-May/004346.html.
 * This means that \c SoSwitch must be listed after \c SoGroup and \c SoFCSelection after
 * \c SoSeparator because both classes inherits the others.
 */
void SoUpdateVBOAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoUpdateVBOAction, SoAction);

    SO_ENABLE(SoUpdateVBOAction, SoSwitchElement);

    SO_ACTION_ADD_METHOD(SoNode, nullAction);

    SO_ENABLE(SoUpdateVBOAction, SoModelMatrixElement);
    SO_ENABLE(SoUpdateVBOAction, SoProjectionMatrixElement);
    SO_ENABLE(SoUpdateVBOAction, SoCoordinateElement);
    SO_ENABLE(SoUpdateVBOAction, SoViewVolumeElement);
    SO_ENABLE(SoUpdateVBOAction, SoViewingMatrixElement);
    SO_ENABLE(SoUpdateVBOAction, SoViewportRegionElement);


    SO_ACTION_ADD_METHOD(SoCamera, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate3, callDoAction);
    SO_ACTION_ADD_METHOD(SoCoordinate4, callDoAction);
    SO_ACTION_ADD_METHOD(SoGroup, callDoAction);
    SO_ACTION_ADD_METHOD(SoSwitch, callDoAction);
    SO_ACTION_ADD_METHOD(SoShape, callDoAction);
    SO_ACTION_ADD_METHOD(SoIndexedFaceSet, callDoAction);

    SO_ACTION_ADD_METHOD(SoSeparator, callDoAction);
    SO_ACTION_ADD_METHOD(SoFCSelection, callDoAction);
}

SoUpdateVBOAction::SoUpdateVBOAction()
{
    SO_ACTION_CONSTRUCTOR(SoUpdateVBOAction);
}

SoUpdateVBOAction::~SoUpdateVBOAction() = default;

void SoUpdateVBOAction::finish()
{
    atexit_cleanup();
}

void SoUpdateVBOAction::beginTraversal(SoNode* node)
{
    traverse(node);
}

void SoUpdateVBOAction::callDoAction(SoAction* action, SoNode* node)
{
    node->doAction(action);
}

// ---------------------------------------------------------------

namespace Gui
{
class SoBoxSelectionRenderActionP
{
public:
    SoBoxSelectionRenderActionP(SoBoxSelectionRenderAction* master)
        : master(master)
    {}

    SoBoxSelectionRenderAction* master;
    SoSearchAction* searchaction {nullptr};
    SoSearchAction* selectsearch {nullptr};
    SoSearchAction* camerasearch {nullptr};
    SoGetBoundingBoxAction* bboxaction {nullptr};
    SoBaseColor* basecolor {nullptr};
    SoTempPath* postprocpath {nullptr};
    SoPath* highlightPath {nullptr};
    SoSeparator* localRoot {nullptr};
    SoMatrixTransform* xform {nullptr};
    SoCube* cube {nullptr};
    SoDrawStyle* drawstyle {nullptr};
    SoColorPacker colorpacker;
    SoPathList waiting;  // BUG-5043: see-through shapes to draw together from inside their shadow group

    void initBoxGraph();
    void updateBbox(const SoPath* path);
};

}  // namespace Gui

#undef PRIVATE
#define PRIVATE(p) ((p)->pimpl)
#undef PUBLIC
#define PUBLIC(p) ((p)->master)

// used to initialize the internal storage class with variables
void SoBoxSelectionRenderActionP::initBoxGraph()
{
    this->localRoot = new SoSeparator;
    this->localRoot->ref();
    this->localRoot->renderCaching = SoSeparator::OFF;
    this->localRoot->boundingBoxCaching = SoSeparator::OFF;

    this->xform = new SoMatrixTransform;
    this->cube = new SoCube;

    this->drawstyle = new SoDrawStyle;
    this->drawstyle->style = SoDrawStyleElement::LINES;
    this->basecolor = new SoBaseColor;

    auto lightmodel = new SoLightModel;
    lightmodel->model = SoLightModel::BASE_COLOR;

    auto complexity = new SoComplexity;
    complexity->textureQuality = 0.0f;
    complexity->type = SoComplexityTypeElement::BOUNDING_BOX;

    this->localRoot->addChild(this->drawstyle);
    this->localRoot->addChild(this->basecolor);

    this->localRoot->addChild(lightmodel);
    this->localRoot->addChild(complexity);

    this->localRoot->addChild(this->xform);
    this->localRoot->addChild(this->cube);
}


// used to render shape and non-shape nodes (usually SoGroup or SoSeparator).
void SoBoxSelectionRenderActionP::updateBbox(const SoPath* path)
{
    if (!this->camerasearch) {
        this->camerasearch = new SoSearchAction;
    }

    // find camera used to render node
    this->camerasearch->setFind(SoSearchAction::TYPE);
    this->camerasearch->setInterest(SoSearchAction::LAST);
    this->camerasearch->setType(SoCamera::getClassTypeId());
    this->camerasearch->apply(const_cast<SoPath*>(path));

    if (!this->camerasearch->getPath()) {
        // if there is no camera there is no point rendering the bbox
        return;
    }
    this->localRoot->insertChild(this->camerasearch->getPath()->getTail(), 0);
    this->camerasearch->reset();

    if (!this->bboxaction) {
        this->bboxaction = new SoGetBoundingBoxAction(SbViewportRegion(100, 100));
    }
    this->bboxaction->setViewportRegion(PUBLIC(this)->getViewportRegion());
    this->bboxaction->apply(const_cast<SoPath*>(path));

    SbXfBox3f& box = this->bboxaction->getXfBoundingBox();

    if (!box.isEmpty()) {
        // set cube size
        float x, y, z;
        box.getSize(x, y, z);
        this->cube->width = x;
        this->cube->height = y;
        this->cube->depth = z;

        SbMatrix transform = box.getTransform();  // clazy:exclude=rule-of-two-soft

        // get center (in the local bbox coordinate system)
        SbVec3f center = box.SbBox3f::getCenter();

        // if center != (0,0,0), move the cube
        if (center != SbVec3f(0.0f, 0.0f, 0.0f)) {
            SbMatrix t;
            t.setTranslate(center);
            transform.multLeft(t);
        }
        this->xform->matrix = transform;

        PUBLIC(this)->SoGLRenderAction::apply(this->localRoot);
    }
    // remove camera
    this->localRoot->removeChild(0);
}

SO_ACTION_SOURCE(SoBoxSelectionRenderAction)

// Overridden from parent class.
void SoBoxSelectionRenderAction::initClass()
{
    SO_ACTION_INIT_CLASS(SoBoxSelectionRenderAction, SoGLRenderAction);
}

SoBoxSelectionRenderAction::SoBoxSelectionRenderAction()
    : inherited(SbViewportRegion())
{
    this->constructorCommon();
}

SoBoxSelectionRenderAction::SoBoxSelectionRenderAction(const SbViewportRegion& viewportregion)
    : inherited(viewportregion)
{
    this->constructorCommon();
}

//
// private. called by both constructors
//
void SoBoxSelectionRenderAction::constructorCommon()
{
    SO_ACTION_CONSTRUCTOR(SoBoxSelectionRenderAction);

    PRIVATE(this) = new SoBoxSelectionRenderActionP(this);

    // Initialize local variables
    PRIVATE(this)->initBoxGraph();

    this->hlVisible = false;

    PRIVATE(this)->basecolor->rgb.setValue(1.0f, 0.0f, 0.0f);
    PRIVATE(this)->drawstyle->linePattern = 0xffff;
    PRIVATE(this)->drawstyle->lineWidth = 1.0f;
    PRIVATE(this)->searchaction = nullptr;
    PRIVATE(this)->selectsearch = nullptr;
    PRIVATE(this)->camerasearch = nullptr;
    PRIVATE(this)->bboxaction = nullptr;

    // SoBase-derived objects should be dynamically allocated.
    PRIVATE(this)->postprocpath = new SoTempPath(32);
    PRIVATE(this)->postprocpath->ref();
    PRIVATE(this)->highlightPath = nullptr;
}

SoBoxSelectionRenderAction::~SoBoxSelectionRenderAction()
{
    // clear highlighting node
    if (PRIVATE(this)->highlightPath) {
        PRIVATE(this)->highlightPath->unref();
    }
    PRIVATE(this)->postprocpath->unref();
    PRIVATE(this)->localRoot->unref();

    delete PRIVATE(this)->searchaction;
    delete PRIVATE(this)->selectsearch;
    delete PRIVATE(this)->camerasearch;
    delete PRIVATE(this)->bboxaction;
    delete PRIVATE(this);
}

void SoBoxSelectionRenderAction::apply(SoNode* node)
{
    PRIVATE(this)->waiting.truncate(0);  // of a frame that was given up
    SoGLRenderAction::apply(node);
    if (this->hlVisible) {
        if (!PRIVATE(this)->searchaction) {
            PRIVATE(this)->searchaction = new SoSearchAction;
        }
        PRIVATE(this)->searchaction->setType(SoFCSelection::getClassTypeId());
        PRIVATE(this)->searchaction->setInterest(SoSearchAction::ALL);
        PRIVATE(this)->searchaction->apply(node);
        const SoPathList& pathlist = PRIVATE(this)->searchaction->getPaths();
        if (pathlist.getLength() > 0) {
            for (int i = 0; i < pathlist.getLength(); i++) {
                SoPath* path = pathlist[i];
                assert(path);
                auto selection = static_cast<SoFCSelection*>(path->getTail());
                assert(selection->getTypeId().isDerivedFrom(SoFCSelection::getClassTypeId()));
                if (selection->selected.getValue()
                    && selection->style.getValue() == SoFCSelection::BOX) {
                    PRIVATE(this)->basecolor->rgb.setValue(selection->colorSelection.getValue());
                    if (!PRIVATE(this)->selectsearch) {
                        PRIVATE(this)->selectsearch = new SoSearchAction;
                    }
                    PRIVATE(this)->selectsearch->setType(SoShape::getClassTypeId());
                    PRIVATE(this)->selectsearch->setInterest(SoSearchAction::FIRST);
                    PRIVATE(this)->selectsearch->apply(selection);
                    SoPath* shapepath = PRIVATE(this)->selectsearch->getPath();
                    if (shapepath) {
                        SoPathList list;
                        list.append(shapepath);
                        this->drawBoxes(path, &list);
                    }
                    PRIVATE(this)->selectsearch->reset();
                }
                else if (selection->isHighlighted()
                         && selection->selected.getValue() == SoFCSelection::NOTSELECTED
                         && selection->style.getValue() == SoFCSelection::BOX) {
                    PRIVATE(this)->basecolor->rgb.setValue(selection->colorHighlight.getValue());

                    if (!PRIVATE(this)->selectsearch) {
                        PRIVATE(this)->selectsearch = new SoSearchAction;
                    }
                    PRIVATE(this)->selectsearch->setType(SoShape::getClassTypeId());
                    PRIVATE(this)->selectsearch->setInterest(SoSearchAction::FIRST);
                    PRIVATE(this)->selectsearch->apply(selection);
                    SoPath* shapepath = PRIVATE(this)->selectsearch->getPath();
                    if (shapepath) {
                        SoPathList list;
                        list.append(shapepath);
                        // clear old highlighting node if still active
                        if (PRIVATE(this)->highlightPath) {
                            PRIVATE(this)->highlightPath->unref();
                        }
                        PRIVATE(this)->highlightPath = path;
                        PRIVATE(this)->highlightPath->ref();
                        this->drawBoxes(path, &list);
                    }
                    PRIVATE(this)->selectsearch->reset();
                }
            }
        }
        PRIVATE(this)->searchaction->reset();
    }
}

void SoBoxSelectionRenderAction::apply(SoPath* path)
{
    if (waitForGroup(path)) {
        return;
    }
    SoGLRenderAction::apply(path);
    SoNode* node = path->getTail();
    if (node && node->getTypeId() == SoFCSelection::getClassTypeId()) {
        auto selection = static_cast<SoFCSelection*>(node);

        // This happens when dehighlighting the current shape
        if (PRIVATE(this)->highlightPath == path) {
            PRIVATE(this)->highlightPath->unref();
            PRIVATE(this)->highlightPath = nullptr;
            // FIXME: Doing a redraw to remove the shown bounding box causes
            // some problems when moving the mouse from one shape to another
            // because this will destroy the box immediately
            selection->touch();  // force a redraw when dehighlighting
        }
        else if (selection->isHighlighted()
                 && selection->selected.getValue() == SoFCSelection::NOTSELECTED
                 && selection->style.getValue() == SoFCSelection::BOX) {
            PRIVATE(this)->basecolor->rgb.setValue(selection->colorHighlight.getValue());

            if (!PRIVATE(this)->selectsearch) {
                PRIVATE(this)->selectsearch = new SoSearchAction;
            }
            PRIVATE(this)->selectsearch->setType(SoShape::getClassTypeId());
            PRIVATE(this)->selectsearch->setInterest(SoSearchAction::FIRST);
            PRIVATE(this)->selectsearch->apply(selection);
            SoPath* shapepath = PRIVATE(this)->selectsearch->getPath();
            if (shapepath) {
                SoPathList list;
                list.append(shapepath);
                // clear old highlighting node if still active
                if (PRIVATE(this)->highlightPath) {
                    PRIVATE(this)->highlightPath->unref();
                }
                PRIVATE(this)->highlightPath = path;
                PRIVATE(this)->highlightPath->ref();
                this->drawBoxes(path, &list);
            }
            PRIVATE(this)->selectsearch->reset();
        }
    }
}

namespace Gui
{
// FoamCAD BUG-1673: bumped whenever a frame draws something a redraw of single paths cannot repeat (the box
// highlights). Coin's delayed paths are watched by the view's PartialRedraw itself.
int BoxRenderUnrepeatable = 0;
}  // namespace Gui

void SoBoxSelectionRenderAction::apply(const SoPathList& pathlist, SbBool obeysrules)
{
    if (isRenderingTranspPaths()) {
        drawWaiting();
    }
    else {
        PRIVATE(this)->waiting.truncate(0);  // of a frame that was given up
    }
    // BUG-4155: Coin replays its delayed paths (SoAnnotation, sorted transparency) through this call with
    // obeysrules set, and then walks every path from the head of the first one. A node drawn inside a nested
    // pass of this action (SoSceneTexture2, a shadow map of SoShadowGroup) queues a path that starts at that
    // pass's scene instead of the node this action was applied to; mixed in, Coin indexed past a child list
    // (access violation in SoSeparator::GLRenderInPath). Such a path has nothing to draw in this frame buffer:
    // the main pass queued the same node from the right head.
    // BUG-4386: the same when this action is applied to a path list (the view's So3DAnnotation pass): the
    // shadow maps drawn in that pass queue Coin's SoAnnotation paths (assembly joint markers) from their own
    // scene, so the head of the applied paths is the reference there.
    SoNode* root = nullptr;
    if (obeysrules && this->getWhatAppliedTo() == SoAction::NODE) {
        root = this->getNodeAppliedTo();
    }
    else if (obeysrules && this->getWhatAppliedTo() == SoAction::PATH && this->getPathAppliedTo()) {
        root = this->getPathAppliedTo()->getHead();
    }
    else if (obeysrules && this->getWhatAppliedTo() == SoAction::PATH_LIST && this->getPathListAppliedTo()
             && this->getPathListAppliedTo()->getLength() > 0) {
        root = (*this->getPathListAppliedTo())[0]->getHead();
    }
    if (root) {
        SoPathList own;
        for (int i = 0; i < pathlist.getLength(); i++) {
            if (pathlist[i]->getHead() == root) {
                own.append(pathlist[i]);
            }
        }
        if (own.getLength() != pathlist.getLength()) {
            if (own.getLength() > 0) {
                SoGLRenderAction::apply(own, obeysrules);
            }
            return;
        }
    }
    SoGLRenderAction::apply(pathlist, obeysrules);
}

namespace
{
// The node of a shadow group on the way of a path that draws see-through shapes from there, and the group's place
SoSeeThroughInGroup* drawerOnTheWay(const SoPath* path, int& level)
{
    const auto* full = static_cast<const SoFullPath*>(path);
    for (level = 0; level + 1 < full->getLength(); level++) {
        SoNode* node = full->getNode(level);
        if (!node->isOfType(SoShadowGroup::getClassTypeId())) {
            continue;
        }
        auto* group = static_cast<SoShadowGroup*>(node);
        for (int i = 0; i < full->getIndex(level + 1); i++) {
            if (group->getChild(i)->isOfType(SoSeeThroughInGroup::getClassTypeId())) {
                return static_cast<SoSeeThroughInGroup*>(group->getChild(i));
            }
        }
        return nullptr;
    }
    return nullptr;
}

// What SoGLRenderAction::handleTransparency asks of the shape at the end of a path: is it said to be a solid
bool isSolid(const SoPath* path, const SbViewportRegion& region)
{
    bool solid = false;
    SoCallbackAction walk(region);
    walk.addPreCallback(
        SoShape::getClassTypeId(),
        [](void* found, SoCallbackAction* action, const SoNode*) {
            *static_cast<bool*>(found) = action->getShapeType() == SoShapeHints::SOLID;
            return SoCallbackAction::PRUNE;
        },
        &solid
    );
    walk.apply(const_cast<SoPath*>(path));  // NOLINT
    return solid;
}

bool drawsBackfacesApart(const SoGLRenderAction* action)
{
    return action->getTransparentDelayedObjectRenderType() == SoGLRenderAction::NONSOLID_SEPARATE_BACKFACE_PASS;
}
}  // namespace

// BUG-5043: Coin hands its sorted see-through shapes over one by one, and applies its other see-through paths as a
// list right after them. A shape below a shadow group waits here until that list, or a shape that is not below the same
// group, comes: then those that waited are drawn from inside the group, in the order they came. False: not a path to
// wait for. With "Backface pass" (BUG-5072) Coin hands each shape over twice, first for its back faces; it waits once and
// SoSeeThroughInGroup draws both passes of it.
bool SoBoxSelectionRenderAction::waitForGroup(SoPath* path)
{
    if (!isRenderingTranspPaths()) {
        return false;
    }
    int level = 0;
    SoSeeThroughInGroup* drawer = drawerOnTheWay(path, level);
    SoPathList& waiting = PRIVATE(this)->waiting;
    if (waiting.getLength() > 0 && (!drawer || waiting[0]->findFork(path) < level)) {
        drawWaiting();
    }
    if (drawer && !(drawsBackfacesApart(this) && isRenderingTranspBackfaces())) {
        waiting.append(path);
    }
    return drawer != nullptr;
}

void SoBoxSelectionRenderAction::drawWaiting()
{
    SoPathList& waiting = PRIVATE(this)->waiting;
    if (waiting.getLength() == 0) {
        return;
    }
    const SoPathList paths(waiting);
    waiting.truncate(0);
    int level = 0;
    SoSeeThroughInGroup* drawer = drawerOnTheWay(paths[0], level);
    if (!drawer) {
        return;
    }
    // reset also when the frame is given up by an exception: the node must not keep a list of this call
    struct Order
    {
        SoSeeThroughInGroup* drawer;
        SoPath* way;
        ~Order()
        {
            drawer->action = nullptr;
            drawer->paths = nullptr;
            way->unref();
        }
    } order {drawer, paths[0]->copy(0, level + 1)};
    order.way->ref();
    order.way->append(drawer);
    drawer->action = this;
    drawer->paths = &paths;
    if (!drawsBackfacesApart(this)) {
        SoGLRenderAction::apply(order.way);
        return;
    }
    // Coin may be in either pass of its next shape: the maps are drawn as in the pass of the front faces
    GLint side = GL_BACK;
    glGetIntegerv(GL_CULL_FACE_MODE, &side);
    glCullFace(GL_BACK);
    SoGLRenderAction::apply(order.way);
    glCullFace(static_cast<GLenum>(side));
}

SO_NODE_SOURCE(SoSeeThroughInGroup)

void SoSeeThroughInGroup::initClass()
{
    SO_NODE_INIT_CLASS(SoSeeThroughInGroup, SoNode, "Node");
}

SoSeeThroughInGroup::SoSeeThroughInGroup()
{
    SO_NODE_CONSTRUCTOR(SoSeeThroughInGroup);
}

SbBool SoSeeThroughInGroup::affectsState() const
{
    return false;
}

void SoSeeThroughInGroup::GLRender(SoGLRenderAction* visitor)
{
    // an ordinary pass, or the pass of a shadow map: not for this node
    if (visitor != action || !paths) {
        return;
    }
    const SoPathList& list = *paths;
    paths = nullptr;
    // Coin compares the action's path, place by place, with the path it is applied to. That one ends at this node; it
    // is led to each shape in turn, so the action's own path is the shape's full one from the top of the scene, which
    // the highlights and the delayed drawings copy.
    SoPath* way = visitor->getPathAppliedTo();
    const int level = static_cast<const SoFullPath*>(way)->getLength() - 1;
    const int own = way->getIndex(level);
    visitor->popCurPath(SoAction::IN_PATH);
    // "Backface pass": the back faces of a shape first, then its front faces; a solid is drawn once. Coin tells the two
    // passes apart by a flag nobody else can set. It matters to a solid only, which is therefore drawn as in one pass.
    const bool apart = drawsBackfacesApart(visitor);
    const auto draw = [&](const SoFullPath* path) {
        SoNode* child = path->getNode(level);
        visitor->getState()->push();
        visitor->pushCurPath(path->getIndex(level), child);
        if (!visitor->abortNow()) {
            child->GLRenderInPath(visitor);
        }
        visitor->popCurPath(SoAction::IN_PATH);
        visitor->getState()->pop();
    };
    for (int i = 0; i < list.getLength(); i++) {
        const auto* path = static_cast<const SoFullPath*>(list[i]);
        way->truncate(level);
        for (int place = level; place < path->getLength(); place++) {
            way->append(path->getIndex(place));
        }
        if (apart && !isSolid(path, visitor->getViewportRegion())) {
            glCullFace(GL_FRONT);
            draw(path);
            glCullFace(GL_BACK);
            draw(path);
        }
        else {
            visitor->setTransparentDelayedObjectRenderType(SoGLRenderAction::ONE_PASS);
            draw(path);
            visitor->setTransparentDelayedObjectRenderType(
                apart ? SoGLRenderAction::NONSOLID_SEPARATE_BACKFACE_PASS : SoGLRenderAction::ONE_PASS
            );
        }
    }
    way->truncate(level);
    way->append(own);
    visitor->pushCurPath(own, this);
}

void SoBoxSelectionRenderAction::setColor(const SbColor& color)
{
    PRIVATE(this)->basecolor->rgb = color;
}

const SbColor& SoBoxSelectionRenderAction::getColor()
{
    return PRIVATE(this)->basecolor->rgb[0];
}

void SoBoxSelectionRenderAction::setLinePattern(unsigned short pattern)
{
    PRIVATE(this)->drawstyle->linePattern = pattern;
}

unsigned short SoBoxSelectionRenderAction::getLinePattern() const
{
    return PRIVATE(this)->drawstyle->linePattern.getValue();
}

void SoBoxSelectionRenderAction::setLineWidth(const float width)
{
    PRIVATE(this)->drawstyle->lineWidth = width;
}

float SoBoxSelectionRenderAction::getLineWidth() const
{
    return PRIVATE(this)->drawstyle->lineWidth.getValue();
}

void SoBoxSelectionRenderAction::drawBoxes(SoPath* pathtothis, const SoPathList* pathlist)
{
    ++BoxRenderUnrepeatable;  // BUG-1673
    int i;
    int thispos = static_cast<SoFullPath*>(pathtothis)->getLength() - 1;
    assert(thispos >= 0);
    PRIVATE(this)->postprocpath->truncate(0);  // reset

    for (i = 0; i < thispos; i++) {
        PRIVATE(this)->postprocpath->append(pathtothis->getNode(i));
    }

    // we need to disable accumulation buffer antialiasing while
    // rendering selected objects
    int oldnumpasses = this->getNumPasses();
    this->setNumPasses(1);

    SoState* thestate = this->getState();
    thestate->push();

    for (i = 0; i < pathlist->getLength(); i++) {
        auto path = static_cast<SoFullPath*>((*pathlist)[i]);

        for (int j = 0; j < path->getLength(); j++) {
            PRIVATE(this)->postprocpath->append(path->getNode(j));
        }

        // Previously SoGLRenderAction was used to draw the bounding boxes
        // of shapes in selection paths, by overriding renderstyle state
        // elements to lines drawstyle and simply doing:
        //
        //   SoGLRenderAction::apply(PRIVATE(this)->postprocpath); // Bug
        //
        // This could have the unwanted side effect of rendering
        // non-selected shapes, as they could be part of the path (due to
        // being placed below SoGroup nodes (instead of SoSeparator
        // nodes)) up to the selected shape.
        //
        //
        // A better approach turned out to be to soup up and draw only the
        // bounding boxes of the selected shapes:
        PRIVATE(this)->updateBbox(PRIVATE(this)->postprocpath);

        // Remove temporary path from path buffer
        PRIVATE(this)->postprocpath->truncate(thispos);
    }

    this->setNumPasses(oldnumpasses);
    thestate->pop();
}


#undef PRIVATE
#undef PUBLIC
