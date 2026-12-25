/***************************************************************************
 *   Copyright (c) 2002 Jürgen Riegel <juergen.riegel@web.de>              *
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

#ifndef SRC_APP_PRIVATE_DOCUMENTP_H_
#define SRC_APP_PRIVATE_DOCUMENTP_H_

#ifdef _MSC_VER
#pragma warning(disable : 4834)
#endif

#include <chrono>
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <memory>
#include <vector>
#include <unordered_map>
#include <unordered_set>

#include <boost/bimap.hpp>
#include <boost/graph/adjacency_list.hpp>

#include <CXX/Objects.hxx>

#include <App/DocumentObject.h>
#include <App/DocumentObserver.h>
#include <App/StringHasher.h>
#include <App/ExportInfo.h>
#include <Base/UniqueNameManager.h>

// using VertexProperty = boost::property<boost::vertex_root_t, DocumentObject* >;
using DependencyList = boost::adjacency_list<
    boost::vecS,         // class OutEdgeListS  : a Sequence or an AssociativeContainer
    boost::vecS,         // class VertexListS   : a Sequence or a RandomAccessContainer
    boost::directedS,    // class DirectedS     : This is a directed graph
    boost::no_property,  // class VertexProperty:
    boost::no_property,  // class EdgeProperty:
    boost::no_property,  // class GraphProperty:
    boost::listS         // class EdgeListS:
    >;
using Traits = boost::graph_traits<DependencyList>;
using Vertex = Traits::vertex_descriptor;
using Edge = Traits::edge_descriptor;
using Node = std::vector<size_t>;
using Path = std::vector<size_t>;

namespace App
{
using HasherMap = boost::bimap<StringHasherRef, int>;
class Transaction;
struct SaveCopySession;
struct RestoreSession;  // FoamCAD: stepped restore (RestoreSession.cpp)

// FoamCAD: marks "a document is restoring" (Document::isAnyRestoring) for the length of one slice
// of a stepped restore; between slices the application looks idle. Defined in Document.cpp.
struct StepRestoringScope
{
    StepRestoringScope();
    ~StepRestoringScope();
    StepRestoringScope(const StepRestoringScope&) = delete;
    StepRestoringScope& operator=(const StepRestoringScope&) = delete;
    bool previous {false};
};

// FoamCAD BUG-4271: the slowest object or data file of one stepRestore slice. The restore loops
// call begin() at each item; the item ends at the next begin() or end().
struct RestoreItemClock
{
    std::string name;  ///< the item running now ("" between items)
    std::chrono::steady_clock::time_point start;
    std::string slowest;
    double slowestMs {0};
    void begin(std::string item)
    {
        end();
        name = std::move(item);
        start = std::chrono::steady_clock::now();
    }
    void end()
    {
        if (name.empty()) {
            return;
        }
        const double ms =
            std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
        if (ms > slowestMs) {
            slowestMs = ms;
            slowest = name;
        }
        name.clear();
    }
    void reset()
    {
        name.clear();
        slowest.clear();
        slowestMs = 0;
    }
};

// FoamCAD: where the <Objects>/<ObjectData> loops of Document::readObjects stand, so they can
// be run in time slices (Document::readObjectsStep) or all at once (Document::readObjects).
struct RestoreObjectsState
{
    std::vector<DocumentObject*> objs;
    int phase {0};  ///< 0 creating objects, 1 reading object data, 2 finished
    int count {0};
    int index {0};
    long lastId {0};
    bool keepDigits {false};
    RestoreItemClock* clock {nullptr};  ///< BUG-4271: set by a stepped open
};

// FoamCAD: where Document::afterRestore stands, so it can run in time slices
struct AfterRestoreState
{
    std::vector<DocumentObject*> objArray;
    std::map<DocumentObject*, std::vector<Property*>> propMap;
    std::set<DocumentObject*> objSet;
    std::vector<DocumentObject*> sorted;
    int phase {0};  ///< 0 Property::afterRestore, 1 dependency sort, 2 per-object, 3 finished
    std::size_t index {0};
    bool checkPartial {false};
    bool reload {false};  ///< a partial document must be reopened in full
    RestoreItemClock* clock {nullptr};  ///< BUG-4271: set by a stepped open
};

// FoamCAD: what changed in a document, by object id, since a given sequence number.
// Memory is O(objects x changed properties); ChangeSeq grows by one per recorded event.
struct ChangeJournal
{
    enum class Mode
    {
        Normal,    ///< every event takes a new sequence number
        Fixed,     ///< events are recorded at fixedSeq (replica applying a set from the master)
        Suppress   ///< events are not recorded
    };
    struct Obj
    {
        std::uint64_t created {0};
        std::map<std::string, std::uint64_t> prop;      ///< property name -> seq of last change
        std::map<std::string, std::uint64_t> propGone;  ///< dynamic property removed/renamed away
    };
    struct Tomb
    {
        std::string name;
        std::uint64_t seq {0};
    };
    static constexpr std::size_t maxTombs = 100000;

    std::uint64_t seq {0};
    std::uint64_t tombFloor {0};  ///< exports from an older base raise ResyncRequired
    std::uint64_t fixedSeq {0};
    Mode mode {Mode::Normal};
    std::unordered_map<long, Obj> objs;
    std::map<long, Tomb> tombs;

    /// the sequence number to record an event at, or 0 when it must not be recorded
    std::uint64_t next()
    {
        switch (mode) {
            case Mode::Suppress:
                return 0;
            case Mode::Fixed:
                return fixedSeq;
            default:
                return ++seq;
        }
    }
    /// forget everything: the document state now is the baseline
    void reset()
    {
        objs.clear();
        tombs.clear();
        tombFloor = seq;
    }
};

// Pimpl class
struct DocumentP
{
    // Array to preserve the creation order of created objects
    std::vector<DocumentObject*> objectArray;
    std::unordered_set<App::DocumentObject*> touchedObjs;
    std::unordered_map<std::string, DocumentObject*> objectMap;
    Base::UniqueNameManager objectNameManager;
    Base::UniqueNameManager objectLabelManager;
    std::unordered_map<long, DocumentObject*> objectIdMap;
    std::unordered_map<std::string, bool> partialLoadObjects;
    std::vector<DocumentObjectT> pendingRemove;
    long lastObjectId {};
    DocumentObject* activeObject {nullptr};
    Transaction* activeUndoTransaction {nullptr};
    // pointer to the python class
    Py::Object DocumentPythonObject;
    int iTransactionMode {0};
    bool allowRestoreCancel {false};  // only application-owned new opens may abort
    bool rollback {false};
    bool undoing {false};  ///< document in the middle of undo or redo
    bool committing {false};
    bool opentransaction {false};
    std::bitset<32> StatusBits;
    int iUndoMode {0};
    unsigned int UndoMemSize {0};
    unsigned int UndoMaxStackSize {20};
    std::string programVersion;
    mutable HasherMap hashers;
    std::multimap<const App::DocumentObject*, std::unique_ptr<App::DocumentObjectExecReturn>>
        _RecomputeLog;
    ExportInfo exportInfo;

    StringHasherRef Hasher {new StringHasher};

    // FoamCAD: cooperative save-copy session (Document::beginSaveCopy)
    std::shared_ptr<SaveCopySession> saveSession;
    std::string copyFile;  // FoamCAD (F-22-15): see Document::getCopyFile
    // FoamCAD: bumped wherever the StringHasher table is rebuilt by another save/copy/restore,
    // so a save-copy session can tell its marked-entry state was wiped between slices
    unsigned long hasherGeneration {0};
    std::string lastSaveCopyReason;

    // FoamCAD: stepped restore session (Document::beginRestore)
    std::shared_ptr<RestoreSession> restoreSession;
    std::map<const Base::Persistence*, SteppedRestoreFile*> steppedRestoreFiles;
    std::string lastRestoreReason;
    std::string lastRestoreItem;  ///< BUG-4271: the slowest item of the last stepRestore slice
    double lastRestoreItemMs {0};

    // FoamCAD: Python callable asked by Gui::Document::save()/saveAs() first (Document::setSaveHook)
    Py::Object saveHook;

    // FoamCAD: change journal behind exportChangeSet()/applyChangeSet() (src/App/ChangeSet.cpp)
    ChangeJournal journal;

    Document::PreRecomputeHook _preRecomputeHook;

    DocumentP();

    void addRecomputeLog(const char* why, App::DocumentObject* obj)
    {
        addRecomputeLog(new DocumentObjectExecReturn(why, obj));
    }

    void addRecomputeLog(const std::string& why, App::DocumentObject* obj)
    {
        addRecomputeLog(new DocumentObjectExecReturn(why, obj));
    }

    void addRecomputeLog(DocumentObjectExecReturn* returnCode)
    {
        if (!returnCode->Which) {
            delete returnCode;
            return;
        }
        _RecomputeLog.emplace(returnCode->Which,
                              std::unique_ptr<DocumentObjectExecReturn>(returnCode));
        returnCode->Which->setStatus(ObjectStatus::Error, true);
    }

    void clearRecomputeLog(const App::DocumentObject* obj = nullptr)
    {
        if (!obj) {
            _RecomputeLog.clear();
        }
        else {
            _RecomputeLog.erase(obj);
        }
    }

    void clearDocument()
    {
        objectLabelManager.clear();
        objectArray.clear();
        for (auto& v : objectMap) {
            v.second->setStatus(ObjectStatus::Destroy, true);
            delete (v.second);
            v.second = nullptr;
        }
        objectMap.clear();
        objectNameManager.clear();
        objectIdMap.clear();
    }

    const char* findRecomputeLog(const App::DocumentObject* obj)
    {
        auto range = _RecomputeLog.equal_range(obj);
        if (range.first == range.second) {
            return nullptr;
        }
        return (--range.second)->second->Why.c_str();
    }

    static void findAllPathsAt(const std::vector<Node>& all_nodes,
                               size_t id,
                               std::vector<Path>& all_paths,
                               Path tmp);
    std::vector<App::DocumentObject*>
    topologicalSort(const std::vector<App::DocumentObject*>& objects) const;
    static std::vector<App::DocumentObject*>
    partialTopologicalSort(const std::vector<App::DocumentObject*>& objects);
    static void checkStringHasher(const Base::XMLReader& reader);
    /// FoamCAD: the stepped restore tracks failed files itself (XMLReader::FailedFiles is private)
    static void reportStringHasherFailed();
};

}  // namespace App

#endif  // SRC_APP_PRIVATE_DOCUMENTP_H_
