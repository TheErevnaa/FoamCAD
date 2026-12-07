// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2007 Werner Mayer <wmayer[at]users.sourceforge.net>     *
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


#ifndef PART_FEATUREPARTBOOLEAN_H
#define PART_FEATUREPARTBOOLEAN_H

#include <App/PropertyLinks.h>

#include <Mod/Part/PartGlobal.h>

#include "PartFeature.h"

class FCBRepAlgoAPI_BooleanOperation;

namespace Part
{

class PartExport Boolean: public Part::Feature
{
    PROPERTY_HEADER_WITH_OVERRIDE(Part::Boolean);

public:
    Boolean();
    ~Boolean() override;

    App::PropertyLink Base;
    App::PropertyLink Tool;
    PropertyShapeHistory History;
    App::PropertyBool Refine;
    /// FoamCAD BUG-2478: Refine is on but the refined shape was invalid, so the unrefined one is shown.
    App::PropertyBool RefineSkipped;

    /** @name methods override Feature */
    //@{
    /// recalculate the Feature
    App::DocumentObjectExecReturn* execute() override;
    short mustExecute() const override;
    //@}

    /// returns the type name of the ViewProvider
    const char* getViewProviderName() const override
    {
        return "PartGui::ViewProviderBoolean";
    }

protected:
    virtual BRepAlgoAPI_BooleanOperation* makeOperation(const TopoDS_Shape&, const TopoDS_Shape&) const
        = 0;
    virtual const char* opCode() const = 0;
};

/// FoamCAD BUG-2478 / BUG-2486: whether `refined` may replace `unrefined` (true when CheckModel is off, refine merged
/// nothing, or the refined shape checks valid). Exported so PartDesign's FeatureRefine applies the same rule.
/// BUG-2497: `frame` is the base operand's own Placement; the refined shape is judged moved back by it.
PartExport bool refineIsSound(
    const TopoDS_Shape& unrefined,
    const TopoDS_Shape& refined,
    const TopLoc_Location& frame = TopLoc_Location()
);
/// FoamCAD BUG-2486: refineIsSound for a TopoShape::makeElementRefine result. makeElementRefine refines a copy and,
/// when the refined copy is no longer closed as its input was, returns its input without saying so; a result that
/// IsSame its input is that refusal, so the refine was not applied and is reported as skipped.
PartExport bool elementRefineIsSound(
    const TopoShape& unrefined,
    const TopoShape& refined,
    const TopLoc_Location& frame = TopLoc_Location()
);
/// FoamCAD BUG-2478 / BUG-2486: the console warning when a refine is not applied because it was unsound.
PartExport void reportRefineSkipped(const App::DocumentObject* feature);

}  // namespace Part

#endif  // PART_FEATUREPARTBOOLEAN_H
