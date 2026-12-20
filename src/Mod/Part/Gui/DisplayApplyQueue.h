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

// PLAN-019 P4: builds display meshes of big shapes on a small background pool and applies them to the
// view providers' Coin nodes in short GUI-thread slices.

#ifndef PARTGUI_DISPLAYAPPLYQUEUE_H
#define PARTGUI_DISPLAYAPPLYQUEUE_H

#include <atomic>
#include <chrono>
#include <deque>
#include <functional>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include <QObject>
#include <QThreadPool>

#include <TopoDS_Face.hxx>
#include <TopoDS_Shape.hxx>

#include <Mod/Part/App/DisplayMesh.h>
#include <Mod/Part/PartGlobal.h>

namespace PartGui
{

class ViewProviderPartExt;

/// One request to draw `shape`. Created and owned by a view provider; the build thread writes `built`/`error`.
struct DisplayJob
{
    ViewProviderPartExt* vp = nullptr;      ///< only dereferenced on the GUI thread, and only while *alive
    std::shared_ptr<bool> alive;            ///< the view provider's meshAlive flag
    TopoDS_Shape shape;                     ///< the document's shape (a handle; also the cache key)
    /// FoamCAD (D-B083-1): the object's Shape property when the rendered shape is a new copy at every call (see
    /// ViewProviderPartExt::requestDisplayMesh); null otherwise
    TopoDS_Shape source;
    Part::DisplayMeshParams params;
    TopoDS_Shape work;                      ///< topology copy made on the GUI thread (Mod/Part/DisplayCopyOnGui), else null
    TopoDS_Shape meshed;                    ///< the meshed topology copy, for adoptMesh on apply (null for cache hits)
    bool deepCopy = false;                  ///< copy the geometry too (Mod/Part/DisplayDeepCopy)

    std::atomic<bool> cancel {false};
    std::atomic<long long> cancelRequestedUs {0};  ///< steady-clock microseconds
    std::atomic<long long> finishedUs {0};         ///< when the build thread left the job
    std::shared_ptr<const Part::DisplayMesh> built;  ///< set before the job is queued for apply
    std::string error;
    double applyMs[3] = {0, 0, 0};     ///< cumulative GUI ms after: clear selection, fill nodes, materials
    std::vector<std::pair<TopoDS_Face, TopoDS_Face>> adoptPairs;  ///< (document face, meshed copy's face), see adoptStep
    size_t adoptNext = 0;
    bool adoptPrepared = false;
    /// BUG-2226: applyDisplayJob runs in two GUI turns (selection/highlight clears, then the node fill and materials);
    /// applyPhase says which is next and applyPending that the job must be applied again in the next slice.
    int applyPhase = 0;
    bool applyPending = false;
    /// FoamCAD (BUG-3061): a coarse mesh of the same shape, built and drawn ahead of this (fine) job so that a
    /// heavy body shows within the coarse build time instead of staying undrawn until the fine one is done.
    /// `preview` marks such a job; `previewOf` is the fine job it stands in for (it is drawn only while that job
    /// is still the view provider's build in flight); `previewJob` is the fine job's preview, cancelled with it.
    bool preview = false;
    std::weak_ptr<DisplayJob> previewOf;
    std::shared_ptr<DisplayJob> previewJob;
    /// FoamCAD (BUG-4471): a coarser mesh of a shape already drawn, used only while the view moves
    /// (SoBrepFaceSet::setMovingMesh). Built at the lowest priority, cached, never adopted, not counted as pending.
    bool moving = false;
};

struct DisplayStats
{
    size_t building = 0;        ///< jobs on the build pool, not yet back on the GUI thread
    size_t queued = 0;          ///< built jobs waiting for their apply slice
    unsigned long long applied = 0, dropped = 0, failed = 0, cancels = 0, cacheHits = 0, builds = 0;
    double lastApplyMs = 0, maxApplyMs = 0, maxSliceMs = 0, lastCancelLatencyMs = 0;
    Part::DisplayMesh::Timing lastBuild;  ///< stages of the last finished build (A0)
    double lastGuiApplyMs = 0;            ///< GUI-thread time of the last swap
    double applyStageMaxMs[3] = {0, 0, 0};  ///< largest cumulative ms after each apply stage (see DisplayJob::applyMs)
    double maxAdoptStepMs = 0;              ///< longest single GUI turn spent handing triangulations to the document shape
    double maxAdoptFaceMs = 0;              ///< FoamCAD (BUG-2226/2243): slowest single face handed over (the unit a slice cannot split)
    unsigned long long adopted = 0;         ///< jobs whose document shape has received its triangulations
    unsigned long long previews = 0;        ///< FoamCAD (BUG-3061): coarse preview builds started
    unsigned long long previewsApplied = 0; ///< FoamCAD (BUG-3061): coarse previews drawn before their fine mesh
    unsigned long long movingBuilds = 0;    ///< FoamCAD (BUG-4471): moving meshes built
    unsigned long long movingApplied = 0;   ///< FoamCAD (BUG-4471): moving meshes handed to a face set (built or cached)
    std::vector<std::pair<std::string, double>> slow;  ///< GUI-thread steps of the queue over 20 ms (BUG-2224 diagnosis)
};

class PartGuiExport DisplayApplyQueue: public QObject
{
public:
    /// GUI thread only (the first call creates the queue).
    static DisplayApplyQueue& instance();

    /// Draw job->shape: from the mesh cache if it holds the shape, else build it on the pool first.
    void request(const std::shared_ptr<DisplayJob>& job);
    /// Stop a job (build and apply). The view provider's pointer in the job is never used afterwards.
    void cancel(const std::shared_ptr<DisplayJob>& job);
    /// FoamCAD (BUG-4471): the moving mesh of `fine` (a drawn job): from the cache at once, else built on the pool;
    /// the view provider gets it through applyMovingMesh. The returned job is cancelled like any other.
    std::shared_ptr<DisplayJob> requestMoving(const std::shared_ptr<DisplayJob>& fine);
    /// FoamCAD (BUG-4471): the mesh parameters of the moving mesh: the stock angular deflection (28.5 deg) where
    /// the fine mesh is finer, and twice the linear deflection and its cap.
    static Part::DisplayMeshParams movingParams(const Part::DisplayMeshParams& fine);

    /// Jobs not yet drawn: building plus queued.
    size_t pending() const
    {
        return stats_.building + queue.size() + adoptQueue.size();
    }
    DisplayStats stats() const;
    void resetMaxima();
    /// Runs `callback` (GUI thread) once nothing is pending; at once (next event loop turn) if idle already.
    void whenIdle(std::function<void()> callback);

private:
    DisplayApplyQueue();
    /// FoamCAD (BUG-3061): start the build of `job` on the pool (a coarse preview runs at priority 1, before fine builds).
    void build(const std::shared_ptr<DisplayJob>& job, int priority);
    void onBuilt(const std::shared_ptr<DisplayJob>& job);
    void enqueueApply(const std::shared_ptr<DisplayJob>& job);
    void schedule();
    /// FoamCAD (BUG-3299): the next slice after `ms` (adoption waits for a detached shape writer)
    void scheduleAfter(int ms);
    void runSlice();
    void notifyIdle();
    void noteSlow(const char* what, double ms);  ///< records a GUI-thread step >= 20 ms into DisplayStats::slow
    void releaseTopology(DisplayJob& job);  ///< W7-X30b: frees the job's topology copies on a pool thread
    void releaseOffThread(Part::DisplayMeshCache::Released&& released);  ///< W7-X30b: the same for cache entries

    QThreadPool pool;
    std::deque<std::shared_ptr<DisplayJob>> queue;
    std::deque<std::shared_ptr<DisplayJob>> adoptQueue;  ///< drawn jobs whose document shape still awaits its triangulations
    std::vector<std::function<void()>> idleCallbacks;
    DisplayStats stats_;
    bool sliceScheduled = false;
    /// FoamCAD (BUG-2226/2243): what the next face adoption / apply turn may cost: the slowest recent one (decays by
    /// a tenth per slice, so one outlier does not throttle the queue for good). A slice starts no unit that would
    /// take it past its budget, unless it has done nothing yet (progress).
    double adoptFaceMs = 0;
    double applyTurnMs = 0;
    static constexpr double sliceBudgetMs = 6.0;
    static constexpr int adoptRetryMs = 10;
    /// FoamCAD (BUG-4500): after a slice that drew a mesh, the next slice waits this long, so it does not share an
    /// event-loop turn with the redraw the new mesh asks for (run 6o: a 6 ms slice plus a 13.5 ms first full render
    /// made one 18-27 ms turn at the end of the pavilion cold show)
    static constexpr int renderGapMs = 16;
};

}  // namespace PartGui

#endif  // PARTGUI_DISPLAYAPPLYQUEUE_H
