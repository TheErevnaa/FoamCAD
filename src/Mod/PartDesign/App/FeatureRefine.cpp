// SPDX-License-Identifier: LGPL-2.1-or-later
/****************************************************************************
 *                                                                          *
 *   Copyright (c) 2024 <bgbsww@gmail.com>                                  *
 *                                                                          *
 *   This file is part of FreeCAD.                                          *
 *                                                                          *
 *   FreeCAD is free software: you can redistribute it and/or modify it     *
 *   under the terms of the GNU Lesser General Public License as            *
 *   published by the Free Software Foundation, either version 2.1 of the   *
 *   License, or (at your option) any later version.                        *
 *                                                                          *
 *   FreeCAD is distributed in the hope that it will be useful, but         *
 *   WITHOUT ANY WARRANTY; without even the implied warranty of             *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU       *
 *   Lesser General Public License for more details.                        *
 *                                                                          *
 *   You should have received a copy of the GNU Lesser General Public       *
 *   License along with FreeCAD. If not, see                                *
 *   <https://www.gnu.org/licenses/>.                                       *
 *                                                                          *
 ***************************************************************************/

#include <Standard_Failure.hxx>

#include <App/Application.h>
#include <App/FeaturePythonPyImp.h>
#include <Base/Parameter.h>
#include <Mod/Part/App/FeaturePartBoolean.h>
#include <Mod/Part/App/modelRefine.h>

#include "FeatureRefine.h"
#include "FeaturePy.h"


using namespace PartDesign;

namespace PartDesign
{
PROPERTY_SOURCE(PartDesign::FeatureRefine, PartDesign::Feature)

FeatureRefine::FeatureRefine()
{
    ADD_PROPERTY_TYPE(
        Refine,
        (0),
        "Part Design",
        (App::PropertyType)(App::Prop_None),
        "Refine shape (clean up redundant edges) after operations"
    );
    ADD_PROPERTY_TYPE(
        RefineSkipped,
        (false),
        "Part Design",
        (App::PropertyType)(App::Prop_Output | App::Prop_ReadOnly),
        "Refine is on but refining failed or made the shape invalid, so the unrefined shape is kept"
    );
    // init Refine property
    Base::Reference<ParameterGrp> hGrp = App::GetApplication()
                                             .GetUserParameter()
                                             .GetGroup("BaseApp")
                                             ->GetGroup("Preferences")
                                             ->GetGroup("Mod/PartDesign");
    this->Refine.setValue(hGrp->GetBool("RefineModel", true));
}

bool FeatureRefine::onlyHaveRefined()
{
    if (!Refine.isTouched()) {
        return false;
    }
    if (rawShape.isNull()) {
        return false;
    }
    std::vector<App::Property*> propList;
    getPropertyList(propList);
    for (auto prop : propList) {
        if (prop != &Refine
            /*&& prop != &SuppressedShape*/
            && prop->isTouched()) {
            return false;
        }
    }
    TopoShape result = refineShapeIfActive(rawShape);
    Shape.setValue(result);
    return true;
}
TopoShape FeatureRefine::refineShapeIfActive(
    const TopoShape& oldShape,
    const RefineErrorPolicy onError
) const
{
    // FoamCAD BUG-2486: core patch, for the same reason as Part's boolean (BUG-2478, FeaturePartBoolean.cpp): every
    // PartDesign feature refines here after its own checks and a module cannot intercept a recompute, so a refine that
    // breaks the solid was shown on every recompute. A refined shape that is not sound (Part::refineIsSound) is not
    // used: the unrefined shape is kept, Refine stays on, RefineSkipped says so and the console warns. RefineSkipped
    // is an output property, written from this const helper as Shape is written by the execute that calls it.
    auto& skipped = const_cast<App::PropertyBool&>(RefineSkipped);
    if (!this->Refine.getValue()) {
        if (skipped.getValue()) {
            skipped.setValue(false);
        }
        return oldShape;
    }
    try {
        TopoShape shape = oldShape.makeElementRefine();
        const bool sound = Part::elementRefineIsSound(oldShape, shape);
        if (skipped.getValue() != !sound) {
            skipped.setValue(!sound);
        }
        if (!sound) {
            Part::reportRefineSkipped(this);
            return oldShape;
        }
        return shape;
    }
    catch (Standard_Failure& err) {
        if (onError == RefineErrorPolicy::Warn) {
            Base::Console().warning(fmt::format("Refine failed: {}", err.GetMessageString()).c_str());
            if (!skipped.getValue()) {
                skipped.setValue(true);  // FoamCAD BUG-2486: the unrefined shape is kept
            }
        }
        else {
            throw;
        }
    }
    return oldShape;
}

}  // namespace PartDesign


namespace App
{
/// @cond DOXERR
PROPERTY_SOURCE_TEMPLATE(PartDesign::FeatureRefinePython, PartDesign::FeatureRefine)
template<>
const char* PartDesign::FeatureRefinePython::getViewProviderName() const
{
    return "PartDesignGui::ViewProviderPython";
}
template<>
PyObject* PartDesign::FeatureRefinePython::getPyObject()
{
    if (PythonObject.is(Py::_None())) {
        // ref counter is set to 1
        PythonObject = Py::Object(new FeaturePythonPyT<PartDesign::FeaturePy>(this), true);
    }
    return Py::new_reference_to(PythonObject);
}
/// @endcond

// explicit template instantiation
template class PartDesignExport FeaturePythonT<PartDesign::FeatureRefine>;
}  // namespace App
