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

#include <Mod/Part/App/FCBRepAlgoAPI_Fuse.h>
#include <BRepCheck_Analyzer.hxx>
#include <Standard_Failure.hxx>
#include <TopoDS_Iterator.hxx>
#include <TopExp.hxx>
#include <TopTools_IndexedMapOfShape.hxx>

#include <App/ElementNameChange.h>

#include "FeaturePartFuse.h"
#include "TopoShape.h"
#include "modelRefine.h"
#include "TopoShapeOpCode.h"

FC_LOG_LEVEL_INIT("Part", true, true);

using namespace Part;

namespace Part
{
extern void throwIfInvalidIfCheckModel(const TopoDS_Shape& shape, const TopLoc_Location& frame);
extern void bakeLongLocationChains(TopoShape& shape);
extern bool getRefineModelParameter();
}  // namespace Part

PROPERTY_SOURCE(Part::Fuse, Part::Boolean)


Fuse::Fuse() = default;

BRepAlgoAPI_BooleanOperation* Fuse::makeOperation(const TopoDS_Shape& base, const TopoDS_Shape& tool) const
{
    // Let's call algorithm computing a fuse operation:
    return new FCBRepAlgoAPI_Fuse(base, tool);
}

const char* Fuse::opCode() const
{
    return Part::OpCodes::Fuse;
}

// ----------------------------------------------------

PROPERTY_SOURCE(Part::MultiFuse, Part::Feature)


MultiFuse::MultiFuse()
{
    ADD_PROPERTY(Shapes, (nullptr));
    Shapes.setSize(0);
    ADD_PROPERTY_TYPE(
        History,
        (ShapeHistory()),
        "Boolean",
        (App::PropertyType)(App::Prop_Output | App::Prop_Transient | App::Prop_Hidden),
        "Shape history"
    );
    History.setSize(0);

    ADD_PROPERTY_TYPE(
        Refine,
        (0),
        "Boolean",
        (App::PropertyType)(App::Prop_None),
        "Refine shape (clean up redundant edges) after this boolean operation"
    );

    this->Refine.setValue(getRefineModelParameter());
    ADD_PROPERTY_TYPE(
        RefineSkipped,
        (false),
        "Boolean",
        (App::PropertyType)(App::Prop_Output | App::Prop_ReadOnly),
        "True when Refine is on but refining made the shape invalid, so the unrefined result is shown"
    );
}

short MultiFuse::mustExecute() const
{
    if (Shapes.isTouched()) {
        return 1;
    }
    return 0;
}

App::DocumentObjectExecReturn* MultiFuse::execute()
{
    std::vector<TopoShape> shapes;
    std::vector<App::DocumentObject*> obj = Shapes.getValues();

    std::vector<App::DocumentObject*>::iterator it;
    for (it = obj.begin(); it != obj.end(); ++it) {
        shapes.push_back(Feature::getTopoShape(*it, ShapeOption::ResolveLink | ShapeOption::Transform));
    }

    bool argumentsAreInCompound = false;
    TopoShape compoundOfArguments;

    // if only one source shape, and it is a compound - fuse children of the compound
    const int maxIterations = 1'000'000;  // will trigger "not enough shape objects linked" error
                                          // below if ever reached
    for (int i = 0; shapes.size() == 1 && i < maxIterations; ++i) {
        compoundOfArguments = shapes[0];
        TopoDS_Shape shape = compoundOfArguments.getShape();
        if (!shape.IsNull() && shape.ShapeType() == TopAbs_COMPOUND) {
            shapes.clear();
            shapes = compoundOfArguments.getSubTopoShapes();
            argumentsAreInCompound = true;
        }
        else {
            break;
        }
    }

    if (shapes.size() >= 2) {
        try {
            std::vector<ShapeHistory> history;
            FCBRepAlgoAPI_Fuse mkFuse;
            TopTools_ListOfShape shapeArguments, shapeTools;
            const TopoShape& shape = shapes.front();
            if (shape.isNull()) {
                throw Base::RuntimeError("Input shape is null");
            }
            shapeArguments.Append(shape.getShape());

            for (auto it2 = shapes.begin() + 1; it2 != shapes.end(); ++it2) {
                if (it2->isNull()) {
                    throw Base::RuntimeError("Input shape is null");
                }
                shapeTools.Append(it2->getShape());
            }

            mkFuse.SetArguments(shapeArguments);
            mkFuse.SetTools(shapeTools);
            mkFuse.setAutoFuzzy();
            mkFuse.Build();

            if (!mkFuse.IsDone()) {
                throw Base::RuntimeError("MultiFusion failed");
            }

            TopoShape res(0);
            res = res.makeShapeWithElementMap(mkFuse.Shape(), MapperMaker(mkFuse), shapes, OpCodes::Fuse);
            for (const auto& it2 : shapes) {
                history.push_back(buildHistory(mkFuse, TopAbs_FACE, res.getShape(), it2.getShape()));
            }
            if (res.isNull()) {
                throw Base::RuntimeError("Resulting shape is null");
            }

            bakeLongLocationChains(res);  // FoamCAD BUG-2488, as Part::Boolean (keeps the face order of the history)
            // FoamCAD BUG-2497: judged in the first operand's own frame, as Part::Boolean
            throwIfInvalidIfCheckModel(res.getShape(), shape.getShape().Location());

            bool skipped = false;
            if (this->Refine.getValue()) {
                try {
                    // FoamCAD BUG-2535: core patch; refine a topology copy (geometry shared), as makeElementRefine
                    // does (BUG-2474). The fuse result shares its operands' untouched edges and vertices, and the
                    // face uniter's ShapeFix rewrote their tolerances in place, so recomputing a MultiFuse damaged
                    // the input bodies (a healed PavilionShell went 0.0102 -> 4.07e7 mm under ShellPlugged).
                    // FoamCAD BUG-5115: the refined shape gets names of its own, as with Part::Fuse. The names of the
                    // unrefined fuse were left on it: after a merge they named other faces and edges.
                    // Without a string table each name holds the names of both pieces a merged face was made of in full:
                    // in a chain of fuses of plain boxes they doubled at every step.
                    if (!res.Hasher) {
                        res.Hasher = getDocument()->getStringHasher();
                    }
                    TopoShape source = res.makeElementCopy(nullptr, false);
                    BRepBuilderAPI_RefineModel mkRefine(source.getShape());
                    if (refineIsSound(res.getShape(), mkRefine.Shape(), shape.getShape().Location())) {
                        TopoShape refined(res.Tag, res.Hasher);
                        nameRefined(refined, source, mkRefine);
                        res = refined;
                        // the copy keeps the order of the faces
                        ShapeHistory hist = buildHistory(mkRefine, TopAbs_FACE, res.getShape(), source.getShape());
                        for (auto& jt : history) {
                            jt = joinHistory(jt, hist);
                        }
                    }
                    else {
                        skipped = true;  // BUG-2478: the unrefined result, proven valid above
                        reportRefineSkipped(this);
                    }
                }
                catch (Standard_Failure&) {
                    // do nothing
                }
            }

            if (argumentsAreInCompound) {
                // combine histories of every child of source compound into one
                ShapeHistory overallHist;
                TopTools_IndexedMapOfShape facesOfCompound;
                TopAbs_ShapeEnum type = TopAbs_FACE;
                TopExp::MapShapes(compoundOfArguments.getShape(), type, facesOfCompound);
                for (std::size_t iChild = 0; iChild < history.size();
                     iChild++) {  // loop over children of source compound
                    // for each face of a child, find the inex of the face in compound, and assign
                    // the corresponding right-hand-size of the history
                    TopTools_IndexedMapOfShape facesOfChild;
                    TopExp::MapShapes(shapes[iChild].getShape(), type, facesOfChild);
                    for (std::pair<const int, ShapeHistory::List>& histitem :
                         history[iChild].shapeMap) {  // loop over elements of history - that is -
                                                      // over faces of the child of source compound
                        int iFaceInChild = histitem.first;
                        ShapeHistory::List& iFacesInResult = histitem.second;
                        const TopoDS_Shape& srcFace = facesOfChild(
                            iFaceInChild + 1
                        );  //+1 to convert our 0-based to OCC 1-bsed conventions
                        int iFaceInCompound = facesOfCompound.FindIndex(srcFace) - 1;
                        overallHist.shapeMap[iFaceInCompound]
                            = iFacesInResult;  // this may overwrite existing info if the same face
                                               // is used in several children of compound. This
                                               // shouldn't be a problem, because the histories
                                               // should match anyway...
                    }
                }
                history.clear();
                history.push_back(overallHist);
            }
            RefineSkipped.setValue(skipped);
            // FoamCAD BUG-5115: this fuse was saved by a version that left it the names of the unrefined one
            if (Data::ElementNameChange::isMisnamed(this->Shape.getShape())) {
                Data::ElementNameChange::distrust(this);
            }
            this->Shape.setValue(res);
            this->History.setValues(history);

            App::DocumentObject* link = Shapes.getValues()[0];
            copyMaterial(link);
            return Part::Feature::execute();
        }
        catch (Standard_Failure& e) {
            return new App::DocumentObjectExecReturn(e.GetMessageString());
        }
    }
    else {
        throw Base::CADKernelError("Not enough shape objects linked");
    }
}
