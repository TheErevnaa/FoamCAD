// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2024 Eric Price (CorvusCorax)                           *
 *                      <eric.price[at]tuebingen.mpg.de>                   *
 *                                                                         *
 *   This file is part of FreeCAD.                                         *
 *                                                                         *
 *   FreeCAD is free software: you can redistribute it and/or modify it    *
 *   under the terms of the GNU Lesser General Public License as           *
 *   published by the Free Software Foundation, either version 2.1 of the  *
 *   License, or (at your option) any later version.                       *
 *                                                                         *
 *   FreeCAD is distributed in the hope that it will be useful, but        *
 *   WITHOUT ANY WARRANTY; without even the implied warranty of            *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU      *
 *   Lesser General Public License for more details.                       *
 *                                                                         *
 *   You should have received a copy of the GNU Lesser General Public      *
 *   License along with FreeCAD. If not, see                               *
 *   <https://www.gnu.org/licenses/>.                                      *
 *                                                                         *
 **************************************************************************/

/**
 * FCBRepAlgoAPI provides a wrapper for various OCCT functions.
 */

#include <FCBRepAlgoAPI_BooleanOperation.h>
#include <BRepBndLib.hxx>
#include <Bnd_Box.hxx>
#include <BRepCheck_Analyzer.hxx>
#include <BRepCheck_Shell.hxx>
#include <BRepCheck_Solid.hxx>
#include <TopExp.hxx>
#include <TopExp_Explorer.hxx>
#include <TopTools_IndexedMapOfShape.hxx>
#include <TopTools_MapOfShape.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Compound.hxx>
#include <algorithm>
#include <cstdlib>
#include <mutex>
#include <thread>
#include <OSD_Parallel.hxx>
#include <OSD_ThreadPool.hxx>
#include <BRep_Builder.hxx>
#include <TopoDS_Shape.hxx>
#include <TopoDS_Iterator.hxx>
#include <Precision.hxx>
#include <FuzzyHelper.h>
#include <App/Application.h>
#include <Base/Console.h>
#include <Base/Parameter.h>
#include "OCCTProgressIndicator.h"

FCBRepAlgoAPI_BooleanOperation::FCBRepAlgoAPI_BooleanOperation()
{
    FCBRepAlgoAPIHelper::boundThreadPool();
    SetRunParallel(Standard_True);
    SetNonDestructive(Standard_True);
}


FCBRepAlgoAPI_BooleanOperation::FCBRepAlgoAPI_BooleanOperation(
    const TopoDS_Shape& theS1,
    const TopoDS_Shape& theS2,
    const BOPAlgo_Operation theOperation
)
    : BRepAlgoAPI_BooleanOperation(theS1, theS2, theOperation)
{
    FCBRepAlgoAPIHelper::boundThreadPool();
    // FoamCAD BUG-2185: these two checks only print a warning. Only Part::Boolean (Cut/Common/Fuse) uses this
    // constructor, and with CheckModel on (the default) it validates the Boolean's result anyway; on the
    // pavilion Cut the base check alone took 18 s of a 47 s recompute. They run when CheckModel is off.
    if (!App::GetApplication()
             .GetUserParameter()
             .GetGroup("BaseApp")
             ->GetGroup("Preferences")
             ->GetGroup("Mod/Part/Boolean")
             ->GetBool("CheckModel", true)) {
        if (!FCBRepAlgoAPIHelper::isValid(theS1)) {
            Base::Console().warning("Base shape is not valid for boolean operation");
        }

        if (!FCBRepAlgoAPIHelper::isValid(theS2)) {
            Base::Console().warning("Tool shape is not valid for boolean operation");
        }
    }

    setAutoFuzzy();
    SetRunParallel(Standard_True);
    SetNonDestructive(Standard_True);
}

void FCBRepAlgoAPI_BooleanOperation::setAutoFuzzy()
{
    FCBRepAlgoAPIHelper::setAutoFuzzy(this);
}


// PLAN-019 P1-PAR: BRepCheck_Analyzer can check sub-shapes concurrently. BUG-3903 (PLAN-027): the parallel check
// is not deterministic: the same K05_loft split compound, checked six times in one process, read invalid 8 of 18
// times; serial, 18 of 18 valid. A false "invalid" refuses a good edit, so the check is serial unless
// FOAMCAD_OCCT_PARALLEL_CHECK=1 asks for the parallel one (A/B measurement). FOAMCAD_OCCT_SERIAL=1 still forces serial.
bool FCBRepAlgoAPIHelper::parallelCheck()
{
    static const bool parallel = std::getenv("FOAMCAD_OCCT_SERIAL") == nullptr
        && std::getenv("FOAMCAD_OCCT_PARALLEL_CHECK") != nullptr;
    return parallel;
}

// BUG-250: boolean wall time on the default pool (one thread per logical core) grew with process age and load; a
// bounded pool, sized once, ran flat. FOAMCAD_OCCT_THREADS overrides the bound. BUG-2461: the Part::Boolean
// features and the checks size it too, so the pool no longer depends on which operation ran first in a process.
void FCBRepAlgoAPIHelper::boundThreadPool()
{
    static std::once_flag once;
    std::call_once(once, [] {
        int threads = 0;
        if (const char* text = std::getenv("FOAMCAD_OCCT_THREADS")) {
            threads = std::atoi(text);
        }
        if (threads <= 0) {
            const int logical = static_cast<int>(std::thread::hardware_concurrency());
            threads = std::max(2, std::min(logical > 0 ? logical : 4, 8));
        }
        OSD_ThreadPool::DefaultPool(threads);
        OSD_Parallel::SetUseOcctThreads(Standard_True);
    });
}

bool FCBRepAlgoAPIHelper::isValid(const TopoDS_Shape& shape)
{
    boundThreadPool();
    return BRepCheck_Analyzer(shape, true, parallelCheck()).IsValid();
}

namespace
{
bool onlySolids(const TopoDS_Shape& shape)
{
    if (shape.ShapeType() == TopAbs_SOLID) {
        return true;
    }
    if (shape.ShapeType() != TopAbs_COMPOUND && shape.ShapeType() != TopAbs_COMPSOLID) {
        return false;
    }
    bool any = false;
    for (TopoDS_Iterator it(shape); it.More(); it.Next(), any = true) {
        if (!onlySolids(it.Value())) {
            return false;
        }
    }
    return any;
}

bool noError(const BRepCheck_Result& result)
{
    for (const BRepCheck_Status status : result.Status()) {
        if (status != BRepCheck_NoError) {
            return false;
        }
    }
    return true;
}
}  // namespace

// BUG-2185: the full check of a pavilion Cut result re-checks 2327 faces copied unchanged from the valid base
// (12 s). A result face that IsSame an input face shares its whole sub-tree (a non-destructive Boolean copies
// what it changes), so its own checks repeat the input's. What a full check also does in the result's context
// is kept: the other faces, with every wire, edge and vertex they hold (shared edges included), and the shell
// (minimum, closed, orientation) and solid checks of the whole shape. Same verdicts as the full check on valid
// results, a defect in a new face, open shells and a refined result (PLAN-021 P1 standalone probe); a wrongly
// trusted invalid input is the counter-example, so only the caller's proven-valid shapes may be passed.
bool FCBRepAlgoAPIHelper::isValid(const TopoDS_Shape& shape, const std::vector<TopoDS_Shape>& trusted)
{
    if (trusted.empty() || shape.IsNull() || !onlySolids(shape)) {
        return isValid(shape);
    }
    boundThreadPool();
    TopTools_MapOfShape known;
    for (const TopoDS_Shape& input : trusted) {
        for (TopExp_Explorer it(input, TopAbs_FACE); it.More(); it.Next()) {
            known.Add(it.Current());
        }
    }
    BRep_Builder builder;
    TopoDS_Compound fresh;
    builder.MakeCompound(fresh);
    bool anyFresh = false;
    TopTools_IndexedMapOfShape faces;
    TopExp::MapShapes(shape, TopAbs_FACE, faces);
    for (int i = 1; i <= faces.Extent(); ++i) {
        if (!known.Contains(faces(i))) {
            builder.Add(fresh, faces(i));
            anyFresh = true;
        }
    }
    if (anyFresh && !BRepCheck_Analyzer(fresh, true, parallelCheck()).IsValid()) {
        return false;
    }
    for (TopExp_Explorer it(shape, TopAbs_SHELL); it.More(); it.Next()) {
        BRepCheck_Shell check(TopoDS::Shell(it.Current()));
        if (!noError(check) || check.Closed() != BRepCheck_NoError
            || check.Orientation() != BRepCheck_NoError) {
            return false;
        }
    }
    for (TopExp_Explorer it(shape, TopAbs_SOLID); it.More(); it.Next()) {
        BRepCheck_Solid check(TopoDS::Solid(it.Current()));
        check.Minimum();
        if (!noError(check)) {
            return false;
        }
    }
    return true;
}

void FCBRepAlgoAPIHelper::setAutoFuzzy(BRepAlgoAPI_BooleanOperation* op)
{
    Bnd_Box bounds;
    for (TopTools_ListOfShape::Iterator it(op->Arguments()); it.More(); it.Next()) {
        BRepBndLib::Add(it.Value(), bounds);
    }
    for (TopTools_ListOfShape::Iterator it(op->Tools()); it.More(); it.Next()) {
        BRepBndLib::Add(it.Value(), bounds);
    }
    op->SetFuzzyValue(
        Part::FuzzyHelper::getBooleanFuzzy() * sqrt(bounds.SquareExtent()) * Precision::Confusion()
    );
}

void FCBRepAlgoAPIHelper::setAutoFuzzy(BRepAlgoAPI_BuilderAlgo* op)
{
    Bnd_Box bounds;
    for (TopTools_ListOfShape::Iterator it(op->Arguments()); it.More(); it.Next()) {
        BRepBndLib::Add(it.Value(), bounds);
    }
    op->SetFuzzyValue(
        Part::FuzzyHelper::getBooleanFuzzy() * sqrt(bounds.SquareExtent()) * Precision::Confusion()
    );
}

void FCBRepAlgoAPI_BooleanOperation::Build()
{
#if OCC_VERSION_HEX >= 0x070600
    // FoamCAD BUG-2166: report progress here too, so a cut by a compound tool (split into
    // recursive sub-cuts that call this overload) still ticks Part::OCCTProgressIndicator.
    Build(Part::OCCTProgressIndicator::getAppIndicator().Start());
#else
    Message_ProgressRange progressRange;
    Build(progressRange);
#endif
}

void FCBRepAlgoAPI_BooleanOperation::Build(const Message_ProgressRange& progressRange)
{
    if (progressRange.UserBreak()) {
        throw Standard_ConstructionError("User aborted");
    }
    if (myOperation == BOPAlgo_CUT && myArguments.Size() == 1 && myTools.Size() == 1
        && myTools.First().ShapeType() == TopAbs_COMPOUND) {
        // cut argument and compound tool
        TopTools_ListOfShape myOriginalArguments = myArguments;
        TopTools_ListOfShape myOriginalTools = myTools;
        RecursiveCutFusedTools(myOriginalArguments, myOriginalTools.First());
        myArguments = myOriginalArguments;
        myTools = myOriginalTools;
    }
    else if (myOperation == BOPAlgo_CUT && myArguments.Size() == 1
             && myArguments.First().ShapeType() == TopAbs_COMPOUND) {
        // cut compound argument
        TopTools_ListOfShape myOriginalArguments = myArguments;
        RecursiveCutCompound(myOriginalArguments.First());
        myArguments = myOriginalArguments;
    }
    else {
#if OCC_VERSION_HEX >= 0x070600
        BRepAlgoAPI_BooleanOperation::Build(progressRange);
#else
        BRepAlgoAPI_BooleanOperation::Build();
#endif
    }
    if (progressRange.UserBreak()) {
        throw Standard_ConstructionError("User aborted");
    }
}

void FCBRepAlgoAPI_BooleanOperation::RecursiveAddTools(const TopoDS_Shape& theTool)
{
    TopoDS_Iterator it(theTool);
    for (; it.More(); it.Next()) {
        if (it.Value().ShapeType() == TopAbs_COMPOUND) {
            RecursiveAddTools(it.Value());
        }
        else {
            myTools.Append(it.Value());
        }
    }
}

void FCBRepAlgoAPI_BooleanOperation::RecursiveCutFusedTools(
    const TopTools_ListOfShape& theOriginalArguments,
    const TopoDS_Shape& theTool
)
{
    // get a list of shapes in the tool compound
    myTools.Clear();
    RecursiveAddTools(theTool);

    // if tool consists of two or more shapes, fuse them together
    if (myTools.Size() >= 2) {
        myArguments.Clear();
        myArguments.Append(myTools.First());
        myTools.RemoveFirst();
        myOperation = BOPAlgo_FUSE;
        Build();

        // restore original state
        myOperation = BOPAlgo_CUT;
        myArguments = theOriginalArguments;

        if (!IsDone()) {
            myShape = {};
            return;
        }

        // use fused shape as new tool
        // if the original tools didn't all touch, the fused shape will be a compound
        // which we convert into a list of shapes so we don't attempt to fuse them again
        myTools.Clear();
        RecursiveAddTools(myShape);
    }

    // do the cut
    Build();
}

void FCBRepAlgoAPI_BooleanOperation::RecursiveCutCompound(const TopoDS_Shape& theArgument)
{
    BRep_Builder builder;
    TopoDS_Compound comp;
    builder.MakeCompound(comp);

    // iterate through shapes in argument compound and cut each one with the tool
    TopoDS_Iterator it(theArgument);
    for (; it.More(); it.Next()) {
        myArguments.Clear();
        myArguments.Append(it.Value());
        Build();

        if (!IsDone()) {
            myShape = {};
            return;
        }

        builder.Add(comp, myShape);
    }

    // result is a compound of individual cuts
    myShape = comp;
}
