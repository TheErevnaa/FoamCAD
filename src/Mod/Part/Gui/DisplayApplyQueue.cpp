// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2026 FoamCAD contributors                               *
 *                                                                         *
 *   This file is part of the FoamCAD CAx development system.              *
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
 *   You should have received a copy of the GNU Library General Public    *
 *   License along with this library; see the file COPYING.LIB. If not,    *
 *   write to the Free Software Foundation, Inc., 59 Temple Place,         *
 *   Suite 330, Boston, MA  02111-1307, USA                                *
 *                                                                         *
 ***************************************************************************/

#include <algorithm>

#include <QMetaObject>
#include <QRunnable>
#include <QThread>
#include <QTimer>

#include <BRep_Builder.hxx>
#include <BRep_Tool.hxx>
#include <Poly_PolygonOnTriangulation.hxx>
#include <Poly_Triangulation.hxx>
#include <Standard_Failure.hxx>
#include <TopExp_Explorer.hxx>
#include <TopLoc_Location.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Edge.hxx>

#include <App/Application.h>
#include <Base/Console.h>
#include <Base/Parameter.h>
#include <Gui/Application.h>
#include <Mod/Part/App/PropertyTopoShape.h>

#include "DisplayApplyQueue.h"
#include "ViewProviderExt.h"


using namespace PartGui;

namespace
{
using Clock = std::chrono::steady_clock;

long long nowUs()
{
    return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now().time_since_epoch()).count();
}

double msSince(Clock::time_point since)
{
    return std::chrono::duration<double, std::milli>(Clock::now() - since).count();
}

// Build thread: pairs the faces of the document's shape with those of the meshed copy (read only on both).
void prepareAdopt(DisplayJob& job)
{
    TopExp_Explorer faces(job.shape, TopAbs_FACE);
    TopExp_Explorer copies(job.meshed, TopAbs_FACE);
    for (; faces.More() && copies.More(); faces.Next(), copies.Next()) {
        job.adoptPairs.emplace_back(TopoDS::Face(faces.Current()), TopoDS::Face(copies.Current()));
    }
    job.adoptPrepared = true;
}

// FoamCAD: gives the document's shape the triangulations (and the edges' polygons on them) of the meshed structural
// copy, face by face, for about budgetMs; returns true when all faces are done. This is what the former
// background path did in one go (adoptMesh), split so that a 2000-face model costs several short GUI turns.
// FoamCAD (BUG-2226/2243): a face is started only when `faceEstimateMs` (the slowest recent face) still fits in the
// budget; the step's first face always runs. Each face's cost raises the estimate and `slowestFaceMs`.
bool adoptStep(DisplayJob& job, double budgetMs, double& faceEstimateMs, double& slowestFaceMs)
{
    const auto start = Clock::now();
    BRep_Builder builder;
    bool first = true;
    while (job.adoptNext < job.adoptPairs.size()) {
        if (!first && msSince(start) + faceEstimateMs >= budgetMs) {
            break;  // a BSpline face takes 2-6 ms: starting one late overran the slice (BUG-2226)
        }
        first = false;
        const auto faceStart = Clock::now();
        const TopoDS_Face face = job.adoptPairs[job.adoptNext].first;
        const TopoDS_Face copy = job.adoptPairs[job.adoptNext].second;
        job.adoptNext++;
        TopLoc_Location location;
        Handle(Poly_Triangulation) mesh = BRep_Tool::Triangulation(copy, location);
        if (!mesh.IsNull()) {
            builder.UpdateFace(face, mesh);
            TopExp_Explorer edges(face, TopAbs_EDGE);
            TopExp_Explorer edgeCopies(copy, TopAbs_EDGE);
            for (; edges.More() && edgeCopies.More(); edges.Next(), edgeCopies.Next()) {
                TopLoc_Location edgeLocation;
                Handle(Poly_PolygonOnTriangulation) polygon = BRep_Tool::PolygonOnTriangulation(
                    TopoDS::Edge(edgeCopies.Current()), mesh, edgeLocation);
                if (!polygon.IsNull()) {
                    builder.UpdateEdge(TopoDS::Edge(edges.Current()), polygon, mesh, edgeLocation);
                }
            }
        }
        const double faceMs = msSince(faceStart);
        faceEstimateMs = std::max(faceEstimateMs, faceMs);
        slowestFaceMs = std::max(slowestFaceMs, faceMs);
    }
    return job.adoptNext >= job.adoptPairs.size();
}

// FoamCAD (BUG-3061): the parameters of the coarse preview mesh: 8 times the linear deflection (and cap) and an
// angular deflection of about one radian. A curved face then has roughly an eighth of the fine mesh's nodes.
Part::DisplayMeshParams coarseParams(const Part::DisplayMeshParams& fine)
{
    Part::DisplayMeshParams coarse = fine;
    coarse.deviation = fine.deviation * 8.0;
    coarse.maxDeflection = fine.maxDeflection * 8.0;
    coarse.angularDeg = std::max(fine.effectiveAngularDeg(), 57.3);
    coarse.maxAngularDeg = 0.0;
    return coarse;
}

// Only valid on the GUI thread.
bool isUrgent(const std::shared_ptr<DisplayJob>& job)
{
    return job->alive && *job->alive && job->vp->isShow();
}
}  // namespace

DisplayApplyQueue& DisplayApplyQueue::instance()
{
    // never destroyed: the pool's threads and the cache's OCCT handles must not be torn down during static
    // destruction (the view providers cancel their jobs when their documents close)
    static DisplayApplyQueue* queue = new DisplayApplyQueue;
    return *queue;
}

DisplayApplyQueue::DisplayApplyQueue()
{
    pool.setMaxThreadCount(2);
#if QT_VERSION >= QT_VERSION_CHECK(6, 2, 0)
    pool.setThreadPriority(QThread::LowPriority);
#endif
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Part"
    );
    const long megabytes = hGrp->GetInt("DisplayMeshCacheMB", 256);
    Part::DisplayMeshCache::instance().setBudget(static_cast<size_t>(std::max(0L, megabytes)) * 1024 * 1024);

    if (Gui::Application::Instance) {
        // the document's objects are gone one event loop turn after the signal: then drop the meshes of dead shapes
        Gui::Application::Instance->signalDeleteDocument.connect([this](const Gui::Document&) {
            QTimer::singleShot(0, this, [this] {
                Part::DisplayMeshCache::Released released;
                Part::DisplayMeshCache::instance().purgeOrphans(&released);
                releaseOffThread(std::move(released));
            });
        });
    }
}

void DisplayApplyQueue::request(const std::shared_ptr<DisplayJob>& job)
{
    if (auto cached = Part::DisplayMeshCache::instance().find(job->shape, job->params)) {
        job->built = cached;
        stats_.cacheHits++;
        enqueueApply(job);
        return;
    }

    // FoamCAD (BUG-3061): a heavy body used to stay undrawn until its one full-quality mesh was built (10-13 s for
    // the fillet bodies of Pusher_Drone). A shown body that the cache does not hold first gets a coarse mesh, built
    // at a higher pool priority than any fine build, so every shown body appears early; the fine mesh replaces it.
    // Not with Mod/Part/DisplayCopyOnGui (that fallback copies on the GUI thread, once per job) and not for a
    // hidden body. Mod/Part/DisplayCoarseFirst = false switches it off (the check compares both).
    // FoamCAD (BUG-3061, X28b): "shown" is the Visibility property, not isShow(): a new or just-opened object's
    // mode switch is still off (-1) when its first shape is meshed, so isShow() skipped exactly those bodies.
    if (!job->preview && job->work.IsNull() && job->vp->Visibility.getValue()
        && App::GetApplication()
               .GetParameterGroupByPath("User parameter:BaseApp/Preferences/Mod/Part")
               ->GetBool("DisplayCoarseFirst", true)) {
        auto preview = std::make_shared<DisplayJob>();
        preview->vp = job->vp;
        preview->alive = job->alive;
        preview->shape = job->shape;
        preview->source = job->source;  // FoamCAD (D-B083-1)
        preview->params = coarseParams(job->params);
        preview->deepCopy = job->deepCopy;
        preview->preview = true;
        preview->previewOf = job;
        job->previewJob = preview;
        stats_.previews++;
        build(preview, 1);
    }
    build(job, 0);
}

Part::DisplayMeshParams DisplayApplyQueue::movingParams(const Part::DisplayMeshParams& fine)
{
    Part::DisplayMeshParams moving = fine;
    moving.deviation = fine.deviation * 2.0;
    moving.maxDeflection = fine.maxDeflection * 2.0;
    moving.angularDeg = std::max(fine.effectiveAngularDeg(), 28.5);
    moving.maxAngularDeg = 0.0;
    return moving;
}

std::shared_ptr<DisplayJob> DisplayApplyQueue::requestMoving(const std::shared_ptr<DisplayJob>& fine)
{
    auto job = std::make_shared<DisplayJob>();
    job->vp = fine->vp;
    job->alive = fine->alive;
    job->shape = fine->shape;
    job->source = fine->source;  // FoamCAD (D-B083-1)
    job->params = movingParams(fine->params);
    job->deepCopy = fine->deepCopy;
    job->moving = true;
    if (auto cached = Part::DisplayMeshCache::instance().find(job->shape, job->params)) {
        job->built = cached;
        // handed over on a later turn, like a built one: the caller keeps the job before it can arrive
        QMetaObject::invokeMethod(this, [this, job]() { onBuilt(job); }, Qt::QueuedConnection);
        return job;
    }
    build(job, -1);  // after every fine build and preview
    return job;
}

void DisplayApplyQueue::build(const std::shared_ptr<DisplayJob>& job, int priority)
{
    if (job->moving) {
        stats_.movingBuilds++;  // FoamCAD (BUG-4471): not pending: whenIdle waits for drawn meshes only
    }
    else {
        stats_.building++;
        if (!job->preview) {
            stats_.builds++;  // FoamCAD (BUG-3061): previews are counted in DisplayStats::previews
        }
    }
    pool.start(QRunnable::create([this, job] {
        if (!job->cancel.load()) {
            try {
                const bool copyFirst = job->work.IsNull();
                job->built = Part::buildDisplayMesh(
                    copyFirst ? job->shape : job->work,
                    job->params,
                    copyFirst,
                    job->deepCopy,
                    &job->cancel,
                    job->preview || job->moving ? nullptr : &job->meshed  // FoamCAD (BUG-3061/4471): coarse meshes are never adopted
                );
                if (!job->work.IsNull()) {
                    job->meshed = job->work;
                }
                if (job->built && !job->meshed.IsNull() && !job->cancel.load()) {
                    prepareAdopt(*job);
                }
            }
            catch (Standard_Failure& e) {
                job->error = e.GetMessageString() ? e.GetMessageString() : "OCCT failure";
            }
            catch (const std::exception& e) {
                job->error = e.what();
            }
            catch (...) {
                job->error = "unknown error";
            }
        }
        job->finishedUs = nowUs();
        QMetaObject::invokeMethod(
            this,
            [this, job = job]() mutable {
                const auto begin = Clock::now();
                onBuilt(job);
                job.reset();  // the last reference may free a whole topology copy: count it
                noteSlow("onBuilt", msSince(begin));
            },
            Qt::QueuedConnection
        );
    }), priority);
}

void DisplayApplyQueue::cancel(const std::shared_ptr<DisplayJob>& job)
{
    if (!job || job->cancel.exchange(true)) {
        return;
    }
    job->cancelRequestedUs = nowUs();
    stats_.cancels++;
    auto it = std::find(queue.begin(), queue.end(), job);
    if (it != queue.end()) {
        queue.erase(it);
        stats_.dropped++;
        releaseTopology(*job);  // W7-X30b: built, never drawn or adopted
    }
    if (job->previewJob) {
        // FoamCAD (BUG-3061): the coarse stand-in goes with its fine job (its build stops at the next cancel
        // check; the apply slice and onBuilt drop it)
        job->previewJob->cancel = true;
    }
    schedule();  // lets whenIdle() callbacks run if this was the last job
}

void DisplayApplyQueue::onBuilt(const std::shared_ptr<DisplayJob>& job)
{
    if (job->moving) {
        // FoamCAD (BUG-4471): cached for the next show of the same shape; a failed build tells the face set to
        // stop waiting for one
        if (job->cancel.load() || !job->alive || !*job->alive) {
            return;
        }
        if (job->built) {
            Part::DisplayMeshCache::Released evicted;
            Part::DisplayMeshCache::instance().insert(job->shape, job->params, job->built, &evicted);
            releaseOffThread(std::move(evicted));
        }
        if (job->vp->applyMovingMesh(job)) {
            stats_.movingApplied++;
        }
        return;
    }
    stats_.building--;
    if (job->cancel.load()) {
        if (job->cancelRequestedUs.load() && job->finishedUs.load()) {
            stats_.lastCancelLatencyMs = (job->finishedUs.load() - job->cancelRequestedUs.load()) / 1000.0;
        }
        stats_.dropped++;
        releaseTopology(*job);
        schedule();
        return;
    }
    if (!job->alive || !*job->alive) {
        stats_.dropped++;
        releaseTopology(*job);
        schedule();
        return;
    }
    if (job->preview) {
        // FoamCAD (BUG-3061): a coarse mesh is neither cached nor reported as the last build; a failed one is
        // dropped (the fine job reports its own failure).
        if (job->built) {
            enqueueApply(job);
        }
        else {
            stats_.dropped++;
            schedule();
        }
        return;
    }
    if (!job->built) {
        stats_.failed++;
        Base::Console().warning(
            "Cannot build the display mesh of a shape: %s\n",
            job->error.empty() ? "no result" : job->error.c_str()
        );
        job->vp->failDisplayJob(job);
        schedule();
        return;
    }
    stats_.lastBuild = job->built->timing;
    const auto insertStart = Clock::now();
    Part::DisplayMeshCache::Released evicted;
    Part::DisplayMeshCache::instance().insert(job->shape, job->params, job->built, &evicted);
    releaseOffThread(std::move(evicted));  // W7-X30b: an evicted entry may free a whole topology (~100 ms)
    noteSlow("cacheInsert", msSince(insertStart));
    enqueueApply(job);
}

// FoamCAD (W7-X30b): a job that is drawn and adopted, or will never be, may hold the last handles of a whole
// topology copy (the meshed copy, the copy-on-GUI work shape, the adopt pairs' faces). Freeing one took 48-66 ms of
// GUI turn (onBuilt in G4/G5 of async_display_gui_check); a pool thread does it. Only for a job whose build is over.
void DisplayApplyQueue::releaseTopology(DisplayJob& job)
{
    if (job.meshed.IsNull() && job.work.IsNull() && job.adoptPairs.empty()) {
        return;
    }
    pool.start(QRunnable::create(
        [meshed = std::move(job.meshed), work = std::move(job.work), pairs = std::move(job.adoptPairs)] {}
    ));
    job.meshed = TopoDS_Shape();
    job.work = TopoDS_Shape();
    job.adoptPairs.clear();
}

void DisplayApplyQueue::releaseOffThread(Part::DisplayMeshCache::Released&& released)
{
    if (!released.empty()) {
        pool.start(QRunnable::create([released = std::move(released)] {}));
    }
}

void DisplayApplyQueue::enqueueApply(const std::shared_ptr<DisplayJob>& job)
{
    if (isUrgent(job)) {
        // visible objects before hidden ones, first come first served within each group
        auto at = std::find_if(queue.begin(), queue.end(), [](const std::shared_ptr<DisplayJob>& other) {
            return !isUrgent(other);
        });
        queue.insert(at, job);
    }
    else {
        queue.push_back(job);
    }
    schedule();
}

void DisplayApplyQueue::schedule()
{
    if (sliceScheduled) {
        return;
    }
    sliceScheduled = true;
    QTimer::singleShot(0, this, [this] { runSlice(); });
}

void DisplayApplyQueue::scheduleAfter(int ms)
{
    if (sliceScheduled) {
        return;
    }
    sliceScheduled = true;
    QTimer::singleShot(ms, this, [this] { runSlice(); });
}

void DisplayApplyQueue::runSlice()
{
    sliceScheduled = false;
    const auto sliceStart = Clock::now();
    bool worked = false;
    bool drewMesh = false;  // FoamCAD (BUG-4500): the scene changed; a redraw follows this turn
    adoptFaceMs *= 0.9;
    applyTurnMs *= 0.9;
    // Several jobs may share a slice, but a slice ends once it has used its budget; the jobs left run in the
    // next one, after the event loop has handled input and painting. A single job is never split.
    while (!queue.empty()) {
        if (worked && msSince(sliceStart) + applyTurnMs >= sliceBudgetMs) {
            break;  // FoamCAD (BUG-2226/2243): the next apply turn would overrun the slice
        }
        std::shared_ptr<DisplayJob> job = queue.front();
        queue.pop_front();
        if (job->cancel.load() || !job->alive || !*job->alive) {
            stats_.dropped++;
            releaseTopology(*job);
            continue;
        }
        const auto applyStart = Clock::now();
        bool drawn = false;
        try {
            drawn = job->vp->applyDisplayJob(job);
        }
        catch (...) {
            stats_.failed++;
            Base::Console().warning("Cannot draw the display mesh of a shape\n");
            job->vp->failDisplayJob(job);
        }
        if (drawn) {
            applyTurnMs = std::max(applyTurnMs, msSince(applyStart));
            drewMesh = true;
        }
        if (drawn && job->applyPending) {
            // BUG-2226: the first of the job's two GUI turns is done; the second runs in the next slice, after the
            // event loop has handled input and painting
            worked = true;
            queue.push_front(job);
            break;
        }
        if (drawn && job->preview) {
            worked = true;
            stats_.previewsApplied++;  // FoamCAD (BUG-3061): not counted as applied; nothing to adopt
        }
        else if (drawn) {
            worked = true;
            stats_.applied++;
            if (job->previewJob) {
                job->previewJob->cancel = true;  // FoamCAD (BUG-3061): a preview still building is not wanted now
                job->previewJob.reset();
            }
            for (int i = 0; i < 3; i++) {
                stats_.applyStageMaxMs[i] = std::max(stats_.applyStageMaxMs[i], job->applyMs[i]);
            }
            stats_.lastApplyMs = msSince(applyStart);
            if (!job->meshed.IsNull()) {
                adoptQueue.push_back(job);
            }
            stats_.maxApplyMs = std::max(stats_.maxApplyMs, stats_.lastApplyMs);
        }
        else {
            stats_.dropped++;
        }
        if (msSince(sliceStart) >= sliceBudgetMs) {
            break;
        }
    }
    // what is left of the slice goes to handing triangulations to the document shapes of the jobs just drawn.
    // FoamCAD (BUG-3299): not while a detached writer serialises document shapes off this thread (a change-set
    // export or a sliced save reads the same TShapes that UpdateFace/UpdateEdge write); it is retried shortly.
    const bool adoptHeld = !adoptQueue.empty() && Part::PropertyPartShape::detachedWriteRunning();
    while (!adoptHeld && !adoptQueue.empty()) {
        const double remaining = sliceBudgetMs - msSince(sliceStart);
        if (worked && remaining <= adoptFaceMs) {
            break;  // FoamCAD (BUG-2226/2243): not even the next face fits; it starts the next slice
        }
        std::shared_ptr<DisplayJob> job = adoptQueue.front();
        const auto stepStart = Clock::now();
        bool done = true;
        try {
            done = adoptStep(*job, std::max(0.0, remaining), adoptFaceMs, stats_.maxAdoptFaceMs);
        }
        catch (...) {
            Base::Console().warning("Cannot hand the display mesh to the document shape\n");
        }
        worked = true;
        stats_.maxAdoptStepMs = std::max(stats_.maxAdoptStepMs, msSince(stepStart));
        if (done) {
            adoptQueue.pop_front();
            releaseTopology(*job);  // freeing a 2000-face topology copy takes tens of ms
            stats_.adopted++;
        }
    }
    if (worked) {
        stats_.maxSliceMs = std::max(stats_.maxSliceMs, msSince(sliceStart));
        noteSlow("runSlice", msSince(sliceStart));
    }
    if (!queue.empty() || (!adoptQueue.empty() && !adoptHeld)) {
        if (drewMesh) {
            scheduleAfter(renderGapMs);  // FoamCAD (BUG-4500): let the redraw have its own turn
        }
        else {
            schedule();
        }
    }
    else if (adoptHeld) {
        scheduleAfter(adoptRetryMs);
    }
    else if (drewMesh && !idleCallbacks.empty()) {
        scheduleAfter(renderGapMs);  // FoamCAD (BUG-4500): the last mesh's redraw before the idle callbacks
    }
    else {
        notifyIdle();
    }
}

void DisplayApplyQueue::notifyIdle()
{
    if (pending() != 0 || idleCallbacks.empty()) {
        return;
    }
    // FoamCAD (BUG-4500 run 6v): one callback per event-loop turn, in order. All of them in the drain turn (frame
    // warmer, view fit, ...) piled onto the last adopt slice and its redraw: one 17-27 ms stall at the drain.
    std::function<void()> callback = std::move(idleCallbacks.front());
    idleCallbacks.erase(idleCallbacks.begin());
    try {
        callback();
    }
    catch (...) {
        Base::Console().warning("A whenDisplayIdle callback failed\n");
    }
    if (!idleCallbacks.empty()) {
        schedule();
    }
}

void DisplayApplyQueue::whenIdle(std::function<void()> callback)
{
    idleCallbacks.push_back(std::move(callback));
    schedule();
}

DisplayStats DisplayApplyQueue::stats() const
{
    DisplayStats s = stats_;
    s.queued = queue.size();
    return s;
}

void DisplayApplyQueue::noteSlow(const char* what, double ms)
{
    if (ms >= 20.0 && stats_.slow.size() < 64) {
        stats_.slow.emplace_back(what, ms);
    }
}

void DisplayApplyQueue::resetMaxima()
{
    stats_.slow.clear();
    stats_.maxApplyMs = 0;
    stats_.maxSliceMs = 0;
    for (double& v : stats_.applyStageMaxMs) {
        v = 0;
    }
    stats_.maxAdoptStepMs = 0;
    stats_.maxAdoptFaceMs = 0;
}
