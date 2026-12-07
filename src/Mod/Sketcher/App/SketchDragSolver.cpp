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

#include "PreCompiled.h"

#include <chrono>
#include <condition_variable>
#include <mutex>
#include <thread>

#include <Mod/Part/App/Geometry.h>

#include "Constraint.h"
#include "SketchDragSolver.h"


using namespace Sketcher;

struct SketchDragSolver::State
{
    // immutable after construction
    std::vector<GeoElementId> dragged;
    bool relative = false;
    bool fine = false;
    int extGeoCount = 0;
    Sketch::SolverSettings settings;
    std::vector<double> original;
    std::function<void()> onResult;

    // owned inputs, used by the worker only
    std::vector<Part::Geometry*> geometry;
    std::vector<Constraint*> constraints;
    std::unique_ptr<Sketch> work;

    // shared with the GUI thread
    mutable std::mutex m;
    mutable std::condition_variable cv;        // the worker waits for requests
    mutable std::condition_variable resultCv;  // waitFor() waits for results
    bool stopped = false;
    bool haveRequest = false;
    Base::Vector3d request;
    unsigned long requestSeq = 0;
    unsigned long nextSeq = 0;
    unsigned long serial = 0;
    std::shared_ptr<const Result> latest;

    ~State()
    {
        work.reset();  // the Sketch only keeps pointers to the constraints
        for (auto* g : geometry) {
            delete g;
        }
        for (auto* c : constraints) {
            delete c;
        }
    }

    // called with m held
    void publish(std::shared_ptr<const Result> r)
    {
        latest = std::move(r);
        resultCv.notify_all();
        if (onResult && !stopped) {
            onResult();
        }
    }

    bool setUp()
    {
        work = std::make_unique<Sketch>();
        // the worker never logs: Base::Console is not known to be thread safe
        work->setDebugMode(GCS::NoDebug);
        work->setQuiet(true);
        work->setSolverSettings(settings);
        work->setDebugMode(GCS::NoDebug);

        int dof = work->setUpSketch(geometry, constraints, extGeoCount);
        for (auto* g : geometry) {
            delete g;  // Sketch::addGeometry made its own copies
        }
        geometry.clear();

        if (dof < 0 || work->hasConflicts()) {
            return false;
        }
        // the clone must have exactly the unknowns of the live sketch, in the same order
        if (!work->applyParameterValues(original)) {
            return false;
        }
        return work->initMove(dragged, fine) == 0;
    }

    void run()
    {
        bool ok = false;
        try {
            ok = setUp();
        }
        catch (...) {
            ok = false;
        }

        {
            std::lock_guard<std::mutex> lock(m);
            auto r = std::make_shared<Result>();
            r->serial = ++serial;
            r->seq = 0;
            r->status = ok ? 0 : -1;
            publish(std::move(r));
        }
        if (!ok) {
            return;
        }

        while (true) {
            Base::Vector3d target;
            unsigned long seq = 0;
            {
                std::unique_lock<std::mutex> lock(m);
                cv.wait(lock, [this] { return stopped || haveRequest; });
                if (stopped) {
                    return;
                }
                target = request;
                seq = requestSeq;
                haveRequest = false;
            }

            auto t0 = std::chrono::steady_clock::now();
            int status = -2;
            std::vector<double> params;
            try {
                status = work->moveGeometries(dragged, target, relative);
                if (status == 0) {
                    params = work->getParameterValues();
                }
            }
            catch (...) {
                status = -3;
            }
            double ms = std::chrono::duration<double, std::milli>(
                            std::chrono::steady_clock::now() - t0)
                            .count();

            std::lock_guard<std::mutex> lock(m);
            if (stopped) {
                return;  // a stopped session discards its last solve unseen
            }
            auto r = std::make_shared<Result>();
            r->serial = ++serial;
            r->seq = seq;
            r->status = status;
            r->solveMs = ms;
            r->params = std::move(params);
            publish(std::move(r));
        }
    }
};

SketchDragSolver::SketchDragSolver(Setup&& setup)
    : state(std::make_shared<State>())
{
    state->dragged = std::move(setup.dragged);
    state->relative = setup.relative;
    state->fine = setup.fine;
    state->extGeoCount = setup.extGeoCount;
    state->settings = setup.settings;
    state->original = std::move(setup.originalParameters);
    state->onResult = std::move(setup.onResult);
    state->geometry = std::move(setup.geometry);
    state->constraints = std::move(setup.constraints);

    // The worker holds a reference to the state, so a dropped session ends by itself (no join).
    std::shared_ptr<State> st = state;
    std::thread([st] { st->run(); }).detach();
}

SketchDragSolver::~SketchDragSolver()
{
    stop();
}

unsigned long SketchDragSolver::post(const Base::Vector3d& toPoint)
{
    std::lock_guard<std::mutex> lock(state->m);
    unsigned long seq = ++state->nextSeq;
    if (state->stopped) {
        return seq;
    }
    state->request = toPoint;
    state->requestSeq = seq;
    state->haveRequest = true;
    state->cv.notify_one();
    return seq;
}

std::shared_ptr<const SketchDragSolver::Result> SketchDragSolver::takeLatest(
    unsigned long afterSerial
) const
{
    std::lock_guard<std::mutex> lock(state->m);
    if (state->latest && state->latest->serial > afterSerial) {
        return state->latest;
    }
    return nullptr;
}

std::shared_ptr<const SketchDragSolver::Result> SketchDragSolver::waitFor(
    unsigned long wantSeq,
    int timeoutMs
) const
{
    std::unique_lock<std::mutex> lock(state->m);
    bool got = state->resultCv.wait_for(lock, std::chrono::milliseconds(timeoutMs), [&] {
        if (state->stopped) {
            return true;
        }
        if (!state->latest) {
            return false;
        }
        if (state->latest->seq == 0) {
            return state->latest->status != 0;  // setup failed: nothing will ever follow
        }
        return state->latest->seq >= wantSeq;
    });
    if (!got || state->stopped) {
        return nullptr;
    }
    return state->latest;
}

void SketchDragSolver::stop()
{
    std::lock_guard<std::mutex> lock(state->m);
    state->stopped = true;
    state->haveRequest = false;
    state->cv.notify_all();
    state->resultCv.notify_all();
}

const std::vector<double>& SketchDragSolver::originalParameters() const
{
    return state->original;
}
