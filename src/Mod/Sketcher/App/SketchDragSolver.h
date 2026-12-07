/***************************************************************************
 *   Copyright (c) 2026 FoamCAD contributors                               *
 *                                                                         *
 *   This file is part of the FoamCAD / FreeCAD CAx development system.    *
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

// FoamCAD PLAN-019 P5: drag solves run on a worker thread so the GUI thread never waits on planegcs.

#ifndef SKETCHER_SKETCHDRAGSOLVER_H
#define SKETCHER_SKETCHDRAGSOLVER_H

#include <functional>
#include <memory>
#include <vector>

#include <Base/Vector3D.h>
#include <Mod/Sketcher/SketcherGlobal.h>

#include "GeoEnum.h"
#include "Sketch.h"

namespace Part
{
class Geometry;
}

namespace Sketcher
{
class Constraint;

/** A private copy of a solved sketch plus a worker thread that moves it.
 *
 * The GUI thread posts target points (only the newest one is kept) and later takes the newest
 * solved parameter vector, which it writes into the live Sketch with Sketch::applyParameterValues.
 * The object never touches the SketchObject, the document, Python or Qt. It never joins its
 * thread: stop() only sets a flag, and the worker frees its own state when it ends.
 */
class SketcherExport SketchDragSolver
{
public:
    /// A published outcome. seq == 0 is the setup report (status != 0: the session is unusable).
    struct Result
    {
        unsigned long serial = 0;    ///< publication counter, grows with every published result
        unsigned long seq = 0;       ///< number returned by post() this result answers; 0 = setup
        int status = 0;              ///< 0 solved; otherwise the Sketch::moveGeometries status
        double solveMs = 0.0;        ///< wall time of the solve on the worker
        std::vector<double> params;  ///< Sketch::getParameterValues() layout; empty unless status == 0
    };

    struct Setup
    {
        /// owned clones, consumed: geometry is freed once the worker's Sketch has copied it,
        /// the constraints live as long as the session
        std::vector<Part::Geometry*> geometry;
        std::vector<Constraint*> constraints;
        int extGeoCount = 0;
        std::vector<double> originalParameters;  ///< live Sketch::getParameterValues() at drag start
        Sketch::SolverSettings settings;
        std::vector<GeoElementId> dragged;
        bool relative = false;
        bool fine = false;
        /** Called on the worker thread, under the session mutex, after each publication. It must
         *  only post a notification (no calls back into this object, no blocking). Optional. */
        std::function<void()> onResult;
    };

    explicit SketchDragSolver(Setup&& setup);
    ~SketchDragSolver();
    SketchDragSolver(const SketchDragSolver&) = delete;
    SketchDragSolver& operator=(const SketchDragSolver&) = delete;

    /// Queue a target point, replacing any request not yet taken. Never blocks. Returns its seq (>= 1).
    unsigned long post(const Base::Vector3d& toPoint);

    /// The newest published result if its serial is greater than afterSerial, else null.
    std::shared_ptr<const Result> takeLatest(unsigned long afterSerial) const;

    /// Test helper: block until a result with seq >= wantSeq (or a setup failure) is published.
    /// Never used on the GUI thread. Returns null on timeout or after stop().
    std::shared_ptr<const Result> waitFor(unsigned long wantSeq, int timeoutMs) const;

    /// Ask the worker to end. No join; results already published stay readable.
    void stop();

    const std::vector<double>& originalParameters() const;

private:
    struct State;
    std::shared_ptr<State> state;
};

}  // namespace Sketcher

#endif  // SKETCHER_SKETCHDRAGSOLVER_H
