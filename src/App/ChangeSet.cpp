/***************************************************************************
 *   FoamCAD (PLAN-019 P2): change journal, exportChangeSet(), applyChangeSet().
 *
 *   This file is part of the FoamCAD CAx development system, a fork of the
 *   FreeCAD CAx development system.
 *
 *   This library is free software; you can redistribute it and/or
 *   modify it under the terms of the GNU Library General Public
 *   License as published by the Free Software Foundation; either
 *   version 2 of the License, or (at your option) any later version.
 *
 *   This library  is distributed in the hope that it will be useful,
 *   but WITHOUT ANY WARRANTY; without even the implied warranty of
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 *   GNU Library General Public License for more details.
 *
 *   You should have received a copy of the GNU Library General Public
 *   License along with this library; see the file COPYING.LIB. If not,
 *   write to the Free Software Foundation, Inc., 59 Temple Place,
 *   Suite 330, Boston, MA  02111-1307, USA
 *
 ***************************************************************************/

// The idea: every property change, object creation and deletion is journaled per object id
// (private/DocumentP.h, ChangeJournal). exportChangeSet(from) writes the objects and properties
// that changed after `from` as a ZIP in the format exportObjects() uses (Document.xml plus
// property side files). applyChangeSet() writes such a set into another document inside the
// caller's transaction without recomputing; element maps travel inside the shape blobs.

#include <algorithm>
#include <atomic>
#include <cctype>
#include <chrono>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <limits>
#include <locale>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <sstream>
#include <thread>
#include <unordered_map>

#include <FCConfig.h>

#include <Base/Console.h>
#include <Base/Exception.h>
#include <Base/Interpreter.h>
#include <Base/Reader.h>
#include <Base/Tools.h>
#include <Base/Writer.h>

#include "Document.h"
#include "private/DocumentP.h"
#include "Application.h"
#include "ComplexGeoData.h"
#include "ElementNameChange.h"
#include "ElementNamingUtils.h"
#include "GeoFeature.h"
#include "Link.h"
#include "ObjectIdentifier.h"
#include "PropertyExpressionEngine.h"
#include "PropertyGeo.h"
#include "PropertyLinks.h"
#include "PropertyPythonObject.h"
#include "PropertyStandard.h"
#include "Transactions.h"

#ifdef _MSC_VER
#include <zipios++/zipios-config.h>
#endif
#include <zipios++/zipinputstream.h>
#include <zipios++/meta-iostreams.h>

FC_LOG_LEVEL_INIT("App", true, true, true)

using namespace App;

namespace
{
constexpr const char* statusMarker = "#status";  // journal pseudo-property: Touch/Error flags
constexpr long protoVersion = 1;

/// the properties Save() writes (same rule as PropertyContainer::Save/SaveSubset)
bool isPersistent(const PropertyContainer& pc, const Property* prop)
{
    if (!prop || !prop->getName() || prop->testStatus(Property::PropNoPersist)) {
        return false;
    }
    return prop->testStatus(Property::PropDynamic)
        || !(prop->testStatus(Property::Transient) || (pc.getPropertyType(prop) & Prop_Transient));
}

std::set<std::string> persistentNames(const PropertyContainer& pc)
{
    std::map<std::string, Property*> map;
    pc.getPropertyMap(map);
    std::set<std::string> names;
    for (const auto& entry : map) {
        if (isPersistent(pc, entry.second)) {
            names.insert(entry.first);
        }
    }
    return names;
}

std::string toText(std::uint64_t value)
{
    return std::to_string(value);
}

std::uint64_t attrU64(const Base::XMLReader& reader, const char* name)
{
    return std::strtoull(reader.getAttribute<const char*>(name), nullptr, 10);
}

std::vector<std::string> splitNames(const char* text)
{
    std::vector<std::string> out;
    std::string cur;
    for (const char* p = text; p && *p; ++p) {
        if (*p == ',') {
            out.push_back(cur);
            cur.clear();
        }
        else {
            cur += *p;
        }
    }
    if (!cur.empty()) {
        out.push_back(cur);
    }
    return out;
}

/// What exportChangeSet()/changedSince() report: derived from the journal only
struct Delta
{
    struct Entry
    {
        long id {0};
        DocumentObject* obj {nullptr};
        bool created {false};
        std::set<std::string> names;       // properties to carry, "#status" removed
        std::vector<std::string> removed;  // dynamic properties gone
    };
    std::vector<Entry> objs;  // ascending id
    std::vector<std::pair<long, std::string>> deleted;
};

Delta collectDelta(const Document& doc, const ChangeJournal& j, std::uint64_t from)
{
    Delta delta;
    for (const auto& [id, o] : j.objs) {
        Delta::Entry entry;
        entry.created = o.created > from;
        bool any = entry.created;
        for (const auto& [name, seq] : o.prop) {
            if (seq > from) {
                any = true;
                if (name != statusMarker) {
                    entry.names.insert(name);
                }
            }
        }
        for (const auto& [name, seq] : o.propGone) {
            if (seq > from) {
                any = true;
                entry.removed.push_back(name);
            }
        }
        if (!any) {
            continue;
        }
        entry.obj = doc.getObjectByID(id);
        if (!entry.obj) {
            continue;
        }
        entry.id = id;
        if (entry.created) {
            entry.names = persistentNames(*entry.obj);
            entry.removed.clear();
        }
        else {
            // Part::Feature couples Placement and Shape (PartFeature.cpp Feature::onChanged)
            if (entry.names.count("Placement") != entry.names.count("Shape")
                && entry.obj->getPropertyByName("Placement") && entry.obj->getPropertyByName("Shape")) {
                entry.names.insert("Placement");
                entry.names.insert("Shape");
            }
            for (auto it = entry.names.begin(); it != entry.names.end();) {
                const Property* prop = entry.obj->getPropertyByName(it->c_str());
                it = isPersistent(*entry.obj, prop) ? std::next(it) : entry.names.erase(it);
            }
            // a property that was removed and re-added is not "gone"
            entry.removed.erase(std::remove_if(entry.removed.begin(),
                                               entry.removed.end(),
                                               [&](const std::string& n) {
                                                   return entry.obj->getPropertyByName(n.c_str())
                                                       != nullptr;
                                               }),
                                entry.removed.end());
        }
        delta.objs.push_back(std::move(entry));
    }
    std::sort(delta.objs.begin(), delta.objs.end(), [](const auto& a, const auto& b) {
        return a.id < b.id;
    });
    for (const auto& [id, tomb] : j.tombs) {
        if (tomb.seq > from) {
            delta.deleted.emplace_back(id, tomb.name);
        }
    }
    return delta;
}

/// FoamCAD: PropertySheet::Restore only adds cells, so a cell cleared on the master (its address property is
/// among the removed ones) is cleared here first; core reaches the module through its Python method
void clearSheetCell(DocumentObject* obj, const std::string& propName)
{
    const Base::Type sheetType = Base::Type::fromName("Spreadsheet::Sheet");
    if (sheetType.isBad() || !obj->isDerivedFrom(sheetType) || propName.empty() || !std::isupper(static_cast<unsigned char>(propName[0]))) {
        return;
    }
    size_t i = 0;
    while (i < propName.size() && std::isupper(static_cast<unsigned char>(propName[i]))) {
        ++i;
    }
    if (i == propName.size() || !std::all_of(propName.begin() + i, propName.end(), [](unsigned char c) { return std::isdigit(c) != 0; })) {
        return;
    }
    Base::PyGILStateLocker lock;
    try {
        Py::Object py(obj->getPyObject(), true);
        Py::Tuple args(1);
        args.setItem(0, Py::String(propName));
        py.callMemberFunction("clear", args);
    }
    catch (Py::Exception&) {
        PyErr_Clear();
    }
}

/// documents that are applying a change set right now (Property::hasSetValue() checks this first)
std::atomic<int> applyingDocs {0};

/// Objects whose own onChanged() must still run while a change set is applied, because it rebuilds state that
/// is not persisted (enumeration lists, solver data, ...). Everything else only gets DocumentObject's
/// bookkeeping, so a replica never re-derives values the master already holds. Matched with isDerivedFrom().
const std::vector<const char*>& fullOnChangedTypes()
{
    static const std::vector<const char*> types {};
    return types;
}

bool wantsFullOnChanged(const DocumentObject& obj)
{
    static std::vector<Base::Type> resolved;
    static bool done = false;
    if (!done) {
        for (const char* name : fullOnChangedTypes()) {
            Base::Type t = Base::Type::fromName(name);
            if (!t.isBad()) {
                resolved.push_back(t);
            }
        }
        done = true;
    }
    for (const auto& t : resolved) {
        if (obj.isDerivedFrom(t)) {
            return true;
        }
    }
    return false;
}

/// While the properties of a set are being restored: what callbacks wrote that the set (or the replica's
/// previous state) does not say. The values are put back before the apply goes on.
struct ApplyWatch
{
    std::unordered_map<const PropertyContainer*, std::set<std::string>> inSet;  ///< properties carried, per object
    std::set<const Property*> restored;                                         ///< read from the set already
    std::map<Property*, std::unique_ptr<Property>> images;                      ///< value before a foreign write
    int uncopyable {0};
};
thread_local ApplyWatch* activeWatch = nullptr;

/// everything applyChangeSet() reads from the set before it touches the document
struct SetObject
{
    std::string type;
    std::string name;
    std::string viewType;
    std::string error;
    long id {0};
    bool created {false};
    bool touched {false};
    bool invalid {false};
    std::vector<std::string> props;
    std::vector<std::string> removed;
};

/// restores the journal mode and clears the per-set string hashers on every exit path
struct JournalModeScope
{
    ChangeJournal& journal;
    ChangeJournal::Mode oldMode;
    std::uint64_t oldFixed;
    JournalModeScope(ChangeJournal& j, ChangeJournal::Mode mode, std::uint64_t fixed)
        : journal(j)
        , oldMode(j.mode)
        , oldFixed(j.fixedSeq)
    {
        j.mode = mode;
        j.fixedSeq = fixed;
    }
    ~JournalModeScope()
    {
        journal.mode = oldMode;
        journal.fixedSeq = oldFixed;
    }
};

/** FoamCAD BUG-5054: the links of this document to elements of a shape that arrives with a change set.
 *
 * The set brings the shape with a string table of its own, so the names in links that are not in the set
 * mean nothing in the new shape, or another element.
 */
class ElementLinks
{
public:
    /// Before the shape of \c obj is restored; \c isCarried tells whether a property is in the set
    void keep(DocumentObject* obj, const std::function<bool(const Property*)>& isCarried)
    {
        auto geo = foam_cast<GeoFeature*>(obj);
        const auto prop = geo ? geo->getPropertyOfGeometry() : nullptr;
        if (!prop || !isCarried(prop)) {
            return;
        }
        carried.push_back(geo);
        if (Data::ElementNameChange::isMisnamed(*prop->getComplexData())) {
            Data::ElementNameChange::distrust(geo);  // BUG-5115
        }
        Old old {geo, {}, {}};
        for (auto link : PropertyLinkBase::getElementReferences(geo)) {
            if (!isCarried(link)) {
                old.links.insert(link);
            }
        }
        if (old.links.empty()) {
            return;
        }
        prop->getComplexData()->getElementMapSize();  // a pending map is lost with the shape
        old.shape.reset(static_cast<PropertyComplexGeoData*>(prop->Copy()));
        all.push_back(std::move(old));
    }

    /// Once the set is in the document
    void follow()
    {
        for (const auto& old : all) {
            const auto prop = old.geo->getPropertyOfGeometry();
            Data::ElementNameChange change(old.geo, *old.shape->getComplexData(), *prop->getComplexData());
            std::vector<PropertyLinkBase*> links;  // without those the set has removed
            std::set<DocumentObject*> clean;
            for (auto link : PropertyLinkBase::getElementReferences(old.geo)) {
                if (old.links.count(link) == 0) {
                    change.upToDate.insert(link);
                    continue;
                }
                links.push_back(link);
                auto owner = foam_cast<DocumentObject*>(link->getContainer());
                if (owner && !owner->isTouched()) {
                    clean.insert(owner);
                }
            }
            PropertyLinkBase::updateElementReferences(old.geo);
            // another name of the same element is no change of its owner, a lost element is
            for (auto link : links) {
                if (isLost(*link)) {
                    clean.erase(foam_cast<DocumentObject*>(link->getContainer()));
                }
            }
            for (auto owner : clean) {
                owner->purgeTouched();
            }
        }
        for (const auto geo : carried) {
            Data::ElementNameChange::trust(geo);
        }
    }

private:
    static bool isLost(const PropertyLinkBase& link)
    {
        std::vector<DocumentObject*> objs;
        std::vector<std::string> subs;
        link.getLinks(objs, true, &subs, false);
        return std::any_of(subs.begin(), subs.end(), [](const std::string& sub) {
            return Data::hasMissingElement(sub.c_str());
        });
    }

    struct Old
    {
        GeoFeature* geo;
        std::unique_ptr<PropertyComplexGeoData> shape;
        std::set<PropertyLinkBase*> links;
    };
    std::vector<Old> all;
    std::vector<const GeoFeature*> carried;
};

/// FoamCAD (BUG-3299): what an export takes on the owner thread. writeChangeSetZip() makes the payload from it on
/// any thread: Document.xml and the side files in ZipWriter::writeFiles order, each one either its bytes (written on
/// the owner thread) or a detached writer (SteppedSaveFile::detachDocFile: the shapes' binary BREP).
struct CollectedSet
{
    struct Entry
    {
        std::string name;
        std::string bytes;
        std::function<void(std::ostream&)> write;
    };
    std::string xml;
    std::vector<Entry> entries;
};

/// Base::ZipWriter's stream format, so that the buffered bytes equal what the ZIP stream wrote directly
void zipFormat(std::ostream& s)
{
    s.imbue(std::locale::classic());
    s.precision(std::numeric_limits<double>::digits10 + 1);
    s.setf(std::ios::fixed, std::ios::floatfield);
}

/// The owner-thread half of an export: Document.xml into a buffer, then each side file into its own buffer (the
/// stream format carries from one entry to the next, as in the one ZIP stream) or, when it has one, its detached
/// writer instead.
class CollectWriter: public Base::Writer
{
public:
    CollectWriter()
    {
        zipFormat(xml);
    }
    std::ostream& Stream() override
    {
        return current ? *current : xml;
    }
    void writeFiles() override
    {
        std::ostream* last = &xml;
        std::unique_ptr<std::ostringstream> lastBuf;
        size_t index = 0;
        while (index < FileList.size()) {  // a file may add files while it is written (ZipWriter::writeFiles)
            const FileEntry entry = FileList[index++];
            putNextEntry(entry.FileName.c_str());
            indent = 0;
            indBuf[0] = 0;
            CollectedSet::Entry out;
            out.name = entry.FileName;
            if (const auto* stepped = dynamic_cast<const SteppedSaveFile*>(entry.Object)) {
                out.write = stepped->detachDocFile(*this);
            }
            if (!out.write) {
                auto buf = std::make_unique<std::ostringstream>(std::ios::out | std::ios::binary);
                buf->copyfmt(*last);
                current = buf.get();
                try {
                    entry.Object->SaveDocFile(*this);
                }
                catch (...) {
                    current = nullptr;
                    throw;
                }
                current = nullptr;
                out.bytes = buf->str();
                last = buf.get();
                lastBuf = std::move(buf);
            }
            entries.push_back(std::move(out));
        }
    }

    std::ostringstream xml {std::ios::out | std::ios::binary};
    std::vector<CollectedSet::Entry> entries;

private:
    std::ostream* current {nullptr};
};

/// The ZIP of a collected set (any thread; touches no document). A detached writer is dropped as soon as it has
/// written, which ends its hold on the shape (Part: PropertyPartShape::detachedWriteRunning).
std::string writeChangeSetZip(CollectedSet& set)
{
    std::ostringstream out(std::ios::out | std::ios::binary);
    {
        Base::ZipWriter writer(out);
        writer.setLevel(1);
        writer.putNextEntry("Document.xml");
        writer.Stream().write(set.xml.data(), static_cast<std::streamsize>(set.xml.size()));
        set.xml.clear();
        for (auto& entry : set.entries) {
            writer.putNextEntry(entry.name.c_str());
            if (entry.write) {
                auto write = std::move(entry.write);
                entry.write = nullptr;
                write(writer.Stream());
            }
            else {
                writer.Stream().write(entry.bytes.data(), static_cast<std::streamsize>(entry.bytes.size()));
                std::string().swap(entry.bytes);
            }
        }
    }
    return out.str();
}
}  // namespace

struct App::ChangeSetExport::Private
{
    mutable std::mutex mutex;
    mutable std::condition_variable ready;
    bool done {false};
    std::string data;
    std::string error;

    void finish(std::string bytes, std::string failure)
    {
        {
            std::lock_guard<std::mutex> lock(mutex);
            data = std::move(bytes);
            error = std::move(failure);
            done = true;
        }
        ready.notify_all();
    }
};

bool ChangeSetExport::wait(int waitMs) const
{
    std::unique_lock<std::mutex> lock(d->mutex);
    if (waitMs < 0) {
        d->ready.wait(lock, [this] { return d->done; });
        return true;
    }
    return d->ready.wait_for(lock, std::chrono::milliseconds(waitMs), [this] { return d->done; });
}

std::string ChangeSetExport::take(std::string& error)
{
    std::lock_guard<std::mutex> lock(d->mutex);
    error = d->error;
    return std::move(d->data);
}

// ---------------------------------------------------------------------------------------------
// journal hooks

std::uint64_t Document::getChangeSeq() const
{
    return d->journal.seq;
}

std::uint64_t Document::getChangeTombFloor() const
{
    return d->journal.tombFloor;
}

bool Document::isApplyingChangeSet() const
{
    return testStatus(Status::ApplyingChangeSet);
}

bool Document::anyApplyingChangeSet()
{
    return applyingDocs.load(std::memory_order_relaxed) > 0;
}

bool Document::changeSetQuietChange(PropertyContainer* owner, const Property* prop)
{
    auto* obj = dynamic_cast<DocumentObject*>(owner);
    if (!obj || !obj->getDocument() || !obj->getDocument()->isApplyingChangeSet()
        || wantsFullOnChanged(*obj)) {
        return false;
    }
    obj->DocumentObject::onChanged(prop);
    return true;
}

void Document::changeSetBeforeChange(PropertyContainer* owner, Property* prop)
{
    ApplyWatch* watch = activeWatch;
    if (!watch || watch->images.count(prop) || !prop->getName()) {
        return;
    }
    auto* obj = dynamic_cast<DocumentObject*>(owner);
    if (!obj || !obj->getDocument() || !obj->getDocument()->isApplyingChangeSet()
        || !isPersistent(*obj, prop)) {
        return;
    }
    auto it = watch->inSet.find(owner);
    const bool carried = it != watch->inSet.end() && it->second.count(prop->getName()) > 0;
    // a carried property is only "foreign" once its own restore is over; anything else is
    if (carried && !watch->restored.count(prop)) {
        return;
    }
    try {
        if (Property* image = prop->Copy()) {
            watch->images[prop].reset(image);
            return;
        }
    }
    catch (const Base::Exception&) {
    }
    ++watch->uncopyable;
}

void Document::changeSetPropertyRestored(PropertyContainer* owner, Property* prop)
{
    ApplyWatch* watch = activeWatch;
    if (watch && watch->inSet.count(owner)) {
        watch->restored.insert(prop);
    }
}

void Document::changeSetPropertyAdded(PropertyContainer* owner, Property* prop)
{
    // FoamCAD (fix2): the add goes into the undo step before the restore records a value change for the new
    // property, so undo removes the property instead of setting it back to its default
    auto* obj = dynamic_cast<DocumentObject*>(owner);
    if (obj && obj->getDocument() && obj->getDocument()->isApplyingChangeSet()) {
        obj->getDocument()->addOrRemovePropertyOfObject(obj, prop, true);
    }
}

void Document::journalProperty(const DocumentObject* Who, const Property* What)
{
    auto& j = d->journal;
    if (j.mode == ChangeJournal::Mode::Suppress || !Who || !What) {
        return;
    }
    if (testStatus(Status::Restoring) && !testStatus(Status::Importing)) {
        return;  // loading a file: the loaded state becomes the baseline (journalReset)
    }
    if (!isPersistent(*Who, What) || Who->getID() == 0) {
        return;
    }
    const auto seq = j.next();
    auto& o = j.objs[Who->getID()];
    o.prop[What->getName()] = seq;
    o.propGone.erase(What->getName());
}

void Document::journalStatus(const DocumentObject* obj)
{
    auto& j = d->journal;
    if (j.mode == ChangeJournal::Mode::Suppress || !obj || obj->getID() == 0
        || !obj->isAttachedToDocument()) {
        return;
    }
    if (testStatus(Status::Restoring) && !testStatus(Status::Importing)) {
        return;
    }
    j.objs[obj->getID()].prop[statusMarker] = j.next();
}

void Document::journalPropertyGone(const TransactionalObject* Who, const char* name)
{
    auto& j = d->journal;
    if (j.mode == ChangeJournal::Mode::Suppress || !Who || !name
        || !Who->isDerivedFrom<DocumentObject>()) {
        return;
    }
    if (testStatus(Status::Restoring) && !testStatus(Status::Importing)) {
        return;
    }
    const long id = static_cast<const DocumentObject*>(Who)->getID();
    if (id == 0) {
        return;
    }
    const auto seq = j.next();
    auto& o = j.objs[id];
    o.propGone[name] = seq;
    o.prop.erase(name);
}

void Document::journalObjectAdded(const DocumentObject* obj)
{
    auto& j = d->journal;
    if (j.mode == ChangeJournal::Mode::Suppress || !obj
        || (testStatus(Status::Restoring) && !testStatus(Status::Importing))) {
        return;
    }
    const long id = obj->getID();
    j.tombs.erase(id);
    auto& o = j.objs[id];
    o = ChangeJournal::Obj();
    o.created = j.next();
}

void Document::journalObjectRemoved(const DocumentObject* obj)
{
    auto& j = d->journal;
    const long id = obj->getID();
    j.objs.erase(id);
    if (j.mode == ChangeJournal::Mode::Suppress
        || (testStatus(Status::Restoring) && !testStatus(Status::Importing))) {
        return;
    }
    auto& tomb = j.tombs[id];
    tomb.name = obj->getNameInDocument() ? obj->getNameInDocument() : "";
    tomb.seq = j.next();

    if (j.tombs.size() > ChangeJournal::maxTombs) {
        // forget the oldest tenth; exports from before that point need a resync
        std::vector<std::uint64_t> seqs;
        seqs.reserve(j.tombs.size());
        for (const auto& entry : j.tombs) {
            seqs.push_back(entry.second.seq);
        }
        const auto mid = seqs.begin() + static_cast<std::ptrdiff_t>(seqs.size() / 10);
        std::nth_element(seqs.begin(), mid, seqs.end());
        const std::uint64_t cut = *mid;
        for (auto it = j.tombs.begin(); it != j.tombs.end();) {
            it = it->second.seq <= cut ? j.tombs.erase(it) : std::next(it);
        }
        j.tombFloor = std::max(j.tombFloor, cut);
    }
}

void Document::journalReset()
{
    d->journal.reset();
}

void Document::adoptChangeSeq(std::uint64_t seq)
{
    auto& j = d->journal;
    j.objs.clear();
    j.tombs.clear();
    j.seq = seq;
    j.tombFloor = seq;
}

long Document::reserveObjectIds(int n)
{
    if (n <= 0) {
        throw Base::ValueError("reserveObjectIds: n must be positive");
    }
    const long first = d->lastObjectId + 1;
    d->lastObjectId += n;
    return first;
}

long Document::setNextObjectId(long nextId)
{
    if (nextId - 1 > d->lastObjectId) {
        d->lastObjectId = nextId - 1;
    }
    return d->lastObjectId + 1;
}

void Document::changedSince(std::uint64_t fromSeq,
                            std::vector<ChangedObject>& changed,
                            std::vector<std::pair<long, std::string>>& deleted) const
{
    const auto& j = d->journal;
    if (fromSeq < j.tombFloor || fromSeq > j.seq) {
        throw ResyncRequired("change journal does not reach back to sequence " + toText(fromSeq));
    }
    const Delta delta = collectDelta(*this, j, fromSeq);
    for (const auto& entry : delta.objs) {
        ChangedObject co;
        co.id = entry.id;
        co.name = entry.obj->getNameInDocument();
        co.props.assign(entry.names.begin(), entry.names.end());
        changed.push_back(std::move(co));
    }
    deleted = delta.deleted;
}

// ---------------------------------------------------------------------------------------------
// export

std::string Document::exportChangeSet(std::uint64_t fromSeq, ChangeSetInfo* info) const
{
    std::string error;
    return beginExportChangeSet(fromSeq, info, false)->take(error);  // inline: a failure has thrown already
}

std::shared_ptr<ChangeSetExport> Document::beginExportChangeSet(std::uint64_t fromSeq,
                                                                ChangeSetInfo* info,
                                                                bool background) const
{
    const auto& j = d->journal;
    if (fromSeq < j.tombFloor) {
        throw ResyncRequired("change journal starts at sequence " + toText(j.tombFloor)
                             + ", asked for " + toText(fromSeq));
    }
    if (fromSeq > j.seq) {
        throw ResyncRequired("sequence " + toText(fromSeq) + " is newer than this document ("
                             + toText(j.seq) + ")");
    }
    if (isSavingCopy() || isApplyingChangeSet()) {
        throw Base::RuntimeError("exportChangeSet: the document is being saved or written");
    }

    const Delta delta = collectDelta(*this, j, fromSeq);
    for (const auto& entry : delta.objs) {
        if (entry.obj->isFreezed()) {
            // DocumentObject::Save refuses frozen objects
            throw Base::RuntimeError(std::string("exportChangeSet: frozen object ")
                                     + entry.obj->getNameInDocument());
        }
    }

    ChangeSetInfo result;
    result.from = fromSeq;
    result.to = j.seq;
    result.nObjects = static_cast<int>(delta.objs.size());
    result.nDeleted = static_cast<int>(delta.deleted.size());
    for (const auto& entry : delta.objs) {
        result.nCreated += entry.created ? 1 : 0;
    }

    // Shapes register their string hasher with the document while saving; start from nothing so
    // the set carries its own private hasher tables, and leave nothing behind.
    struct HasherReset
    {
        DocumentP* p;
        explicit HasherReset(DocumentP* dp)
            : p(dp)
        {
            p->hashers.clear();
            ++p->hasherGeneration;
        }
        ~HasherReset()
        {
            p->hashers.clear();
            ++p->hasherGeneration;
        }
    } hasherReset(d);

    // FoamCAD (BUG-3299): everything is written into buffers here except the shapes' binary BREP, whose writers
    // hold handles of the shapes; writeChangeSetZip() assembles the same ZIP, on a background thread if asked
    CollectedSet set;
    {
        CollectWriter writer;
        writer.setMode("BinaryBrep");
        writer.putNextEntry("Document.xml");
        auto& s = writer.Stream();
        s << "<?xml version='1.0' encoding='utf-8'?>" << '\n';
        s << R"(<Document SchemaVersion="4" ProgramVersion=")"
          << Application::Config()["BuildVersionMajor"] << "."
          << Application::Config()["BuildVersionMinor"] << "R"
          << Application::Config()["BuildRevision"] << R"(" FileVersion="1">)" << '\n';
        s << "<ChangeSet proto=\"" << protoVersion << "\" from=\"" << result.from << "\" to=\""
          << result.to << "\" baseDocUuid=\"" << Uid.getValueStr() << "\" nExpectedObjects=\""
          << d->objectArray.size() << "\"/>" << '\n';

        s << "<Deleted Count=\"" << delta.deleted.size() << "\">" << '\n';
        for (const auto& [id, name] : delta.deleted) {
            s << "<Obj id=\"" << id << "\" name=\"" << Property::encodeAttribute(name) << "\"/>"
              << '\n';
        }
        s << "</Deleted>" << '\n';

        // properties that are really written, per object (names that vanished are dropped)
        s << "<Objects Count=\"" << delta.objs.size() << "\">" << '\n';
        for (const auto& entry : delta.objs) {
            const DocumentObject* obj = entry.obj;
            s << "<Object type=\"" << obj->getTypeId().getName() << "\" name=\""
              << obj->getNameInDocument() << "\" id=\"" << entry.id << "\"";
            const std::string viewType = obj->getViewProviderNameStored();
            if (viewType != obj->getViewProviderName()) {
                s << " ViewType=\"" << viewType << "\"";
            }
            if (entry.created) {
                s << " Created=\"1\"";
            }
            if (obj->testStatus(ObjectStatus::Touch)) {
                s << " Touched=\"1\"";
            }
            if (obj->testStatus(ObjectStatus::Error)) {
                s << " Invalid=\"1\"";
                if (const char* desc = getErrorDescription(obj)) {
                    s << " Error=\"" << Property::encodeAttribute(desc) << "\"";
                }
            }
            std::string props;
            for (const auto& name : entry.names) {
                props += props.empty() ? name : "," + name;
            }
            s << " Props=\"" << props << "\" Removed=\"" << entry.removed.size() << "\">" << '\n';
            for (const auto& name : entry.removed) {
                s << "<RemovedProp name=\"" << name << "\"/>" << '\n';
            }
            s << "</Object>" << '\n';
        }
        s << "</Objects>" << '\n';

        // Shapes pick their hasher index here and mark their strings. All of them before the first is written
        // (BUG-5054): a table is written with its first shape, and left out if nothing in it is marked by then.
        for (const auto& entry : delta.objs) {
            for (const auto& name : entry.names) {
                if (const Property* prop = entry.obj->getPropertyByName(name.c_str())) {
                    prop->beforeSave();
                }
            }
        }

        s << "<ObjectData Count=\"" << delta.objs.size() << "\">" << '\n';
        writer.incInd();
        for (const auto& entry : delta.objs) {
            const DocumentObject* obj = entry.obj;
            s << writer.ind() << "<Object name=\"" << obj->getNameInDocument() << "\"";
            if (obj->hasExtensions()) {
                s << " Extensions=\"True\"";
            }
            s << ">" << '\n';
            writer.ObjectName = obj->getNameInDocument();  // as DocumentObject::Save does
            obj->saveExtensions(writer);
            obj->SaveSubset(writer, entry.names);
            s << writer.ind() << "</Object>" << '\n';
        }
        writer.decInd();
        s << "</ObjectData>" << '\n';
        s << "</Document>" << '\n';
        writer.writeFiles();
        set.xml = writer.xml.str();
        set.entries = std::move(writer.entries);
    }
    if (info) {
        *info = result;
    }
    auto job = std::make_shared<ChangeSetExport>();
    job->d = std::make_shared<ChangeSetExport::Private>();
    if (!background) {
        job->d->finish(writeChangeSetZip(set), {});
        return job;
    }
    std::thread([state = job->d, collected = std::make_shared<CollectedSet>(std::move(set))]() {
        std::string bytes;
        std::string error;
        try {
            bytes = writeChangeSetZip(*collected);
        }
        catch (const Base::Exception& e) {
            error = e.what();
        }
        catch (const std::exception& e) {
            error = e.what();
        }
        catch (...) {
            error = "unknown failure while writing the change set";
        }
        if (!error.empty()) {
            bytes.clear();
        }
        collected->entries.clear();  // ends any detached writer's hold before the result is seen
        state->finish(std::move(bytes), std::move(error));
    }).detach();
    return job;
}

// ---------------------------------------------------------------------------------------------
// apply

void Document::recordPropertyForUndo(const TransactionalObject* Who, const Property* What)
{
    // what onBeforeChangeProperty() does for the undo stack, without the observer signal
    if (!d->rollback) {
        _checkTransaction(nullptr, What, __LINE__);
        if (d->activeUndoTransaction) {
            d->activeUndoTransaction->addObjectChange(Who, What);
        }
    }
}

Document::ChangeSetInfo Document::applyChangeSet(const std::string& data, const ApplyOptions& opt)
{
    if (isApplyingChangeSet() || testStatus(Status::Restoring) || testStatus(Status::Recomputing)
        || isPerformingTransaction() || isSavingCopy()) {
        throw ChangeSetConflict("applyChangeSet: the document is busy");
    }

    // ---- stage A: read the headers; nothing is changed yet ----
    std::istringstream in(data, std::ios::in | std::ios::binary);
    std::unique_ptr<zipios::ZipInputStream> zip;
    std::unique_ptr<Base::XMLReader> readerPtr;
    ChangeSetInfo info;
    long expectedObjects = -1;
    std::vector<std::pair<long, std::string>> deleted;
    std::vector<SetObject> setObjects;
    try {
        zip = std::make_unique<zipios::ZipInputStream>(in);
        readerPtr = std::make_unique<Base::XMLReader>("<changeset>", *zip);
        if (!readerPtr->isValid()) {
            throw ChangeSetConflict("not a change set (Document.xml missing)");
        }
        Base::XMLReader& reader = *readerPtr;
        reader.readElement("Document");
        reader.DocumentSchema = static_cast<int>(reader.getAttribute<long>("SchemaVersion"));
        reader.ProgramVersion =
            reader.hasAttribute("ProgramVersion") ? reader.getAttribute<const char*>("ProgramVersion")
                                                  : "pre-0.14";
        reader.FileVersion =
            reader.hasAttribute("FileVersion")
            ? static_cast<int>(reader.getAttribute<unsigned long>("FileVersion"))
            : 0;
        reader.readElement("ChangeSet");
        if (reader.getAttribute<long>("proto") != protoVersion) {
            throw ChangeSetConflict("unknown change set protocol "
                                    + std::to_string(reader.getAttribute<long>("proto")));
        }
        info.from = attrU64(reader, "from");
        info.to = attrU64(reader, "to");
        expectedObjects = reader.getAttribute<long>("nExpectedObjects", -1);

        reader.readElement("Deleted");
        const long nDel = reader.getAttribute<long>("Count");
        for (long i = 0; i < nDel; ++i) {
            reader.readElement("Obj");
            const long id = reader.getAttribute<long>("id");
            deleted.emplace_back(id, reader.getAttribute<const char*>("name"));
        }
        reader.readEndElement("Deleted");

        reader.readElement("Objects");
        const long nObj = reader.getAttribute<long>("Count");
        for (long i = 0; i < nObj; ++i) {
            reader.readElement("Object");
            SetObject so;
            so.type = reader.getAttribute<const char*>("type");
            so.name = reader.getAttribute<const char*>("name");
            so.id = reader.getAttribute<long>("id");
            if (reader.hasAttribute("ViewType")) {
                so.viewType = reader.getAttribute<const char*>("ViewType");
            }
            so.created = reader.hasAttribute("Created");
            so.touched = reader.hasAttribute("Touched");
            so.invalid = reader.hasAttribute("Invalid");
            if (reader.hasAttribute("Error")) {
                so.error = reader.getAttribute<const char*>("Error");
            }
            so.props = splitNames(reader.getAttribute<const char*>("Props"));
            const long nRemoved = reader.getAttribute<long>("Removed");
            for (long k = 0; k < nRemoved; ++k) {
                reader.readElement("RemovedProp");
                so.removed.emplace_back(reader.getAttribute<const char*>("name"));
            }
            reader.readEndElement("Object");
            setObjects.push_back(std::move(so));
        }
        reader.readEndElement("Objects");
    }
    catch (const ChangeSetConflict&) {
        throw;
    }
    catch (const std::exception& e) {
        throw ChangeSetConflict(std::string("unreadable change set: ") + e.what());
    }
    catch (...) {
        throw ChangeSetConflict("unreadable change set");
    }
    info.nObjects = static_cast<int>(setObjects.size());
    info.nDeleted = static_cast<int>(deleted.size());

    // ---- stage B: validate against this document; nothing is changed yet ----
    const auto& j = d->journal;
    if (opt.strictBase && info.from != j.seq) {
        throw ChangeSetConflict("set is based on sequence " + toText(info.from)
                                + " but this document is at " + toText(j.seq));
    }
    std::set<long> deletedIds;
    for (const auto& [id, name] : deleted) {
        deletedIds.insert(id);
        if (!opt.strictBase) {
            auto it = j.objs.find(id);
            if (it != j.objs.end()) {
                bool changedHere = it->second.created > info.from;
                for (const auto& [prop, seq] : it->second.prop) {
                    changedHere = changedHere || (seq > info.from && prop != statusMarker);
                }
                if (changedHere) {
                    throw ChangeSetConflict("object " + name + " was deleted by the set but changed here");
                }
            }
        }
    }
    int created = 0;
    int deletedPresent = 0;
    for (const auto& [id, name] : deleted) {
        deletedPresent += getObjectByID(id) ? 1 : 0;
    }
    std::set<std::string> newNames;
    for (const auto& so : setObjects) {
        DocumentObject* existing = getObjectByID(so.id);
        if (existing) {
            if (so.type != existing->getTypeId().getName()
                || so.name != existing->getNameInDocument()) {
                throw ChangeSetConflict("id " + std::to_string(so.id) + " is " + so.name
                                        + " in the set but "
                                        + existing->getNameInDocument() + " here");
            }
            if (!opt.strictBase && !so.created) {
                auto it = j.objs.find(so.id);
                if (it != j.objs.end()) {
                    for (const auto& prop : so.props) {
                        auto pit = it->second.prop.find(prop);
                        if (pit != it->second.prop.end() && pit->second > info.from) {
                            throw ChangeSetConflict("property " + so.name + "." + prop
                                                    + " was changed here after sequence "
                                                    + toText(info.from));
                        }
                    }
                    for (const auto& prop : so.removed) {
                        auto pit = it->second.propGone.find(prop);
                        if (pit != it->second.propGone.end() && pit->second > info.from) {
                            throw ChangeSetConflict("property " + so.name + "." + prop
                                                    + " was removed here after sequence "
                                                    + toText(info.from));
                        }
                    }
                }
            }
        }
        else {
            if (!so.created) {
                throw ChangeSetConflict("object " + so.name + " (id " + std::to_string(so.id)
                                        + ") is not in this document");
            }
            ++created;
            const DocumentObject* sameName = getObject(so.name.c_str());
            if (sameName && deletedIds.find(sameName->getID()) == deletedIds.end()) {
                throw ChangeSetConflict("name " + so.name + " is already used by another object");
            }
            if (!newNames.insert(so.name).second) {
                throw ChangeSetConflict("name " + so.name + " appears twice in the set");
            }
            const Base::Type type =
                Base::Type::getTypeIfDerivedFrom(so.type.c_str(), DocumentObject::getClassTypeId(), true);
            if (type.isBad()) {
                throw ChangeSetConflict("object type " + so.type + " is not known here");
            }
        }
    }
    if (opt.strictBase && expectedObjects >= 0) {
        const long after = static_cast<long>(d->objectArray.size()) - deletedPresent + created;
        if (after != expectedObjects) {
            throw ChangeSetConflict("object count would be " + std::to_string(after)
                                    + " but the sender has " + std::to_string(expectedObjects));
        }
    }

    // ---- stage C: write ----
    struct ApplyingCount
    {
        ApplyingCount() { ++applyingDocs; }
        ~ApplyingCount() { --applyingDocs; }
    } applyingCount;
    Base::ObjectStatusLocker<Status, Document> applyBit(Status::ApplyingChangeSet, this);
    Base::ObjectStatusLocker<Status, Document> keepDigits(Status::KeepTrailingDigits, this);
    JournalModeScope journalMode(d->journal,
                                 opt.record          ? ChangeJournal::Mode::Normal
                                     : opt.adoptSeq ? ChangeJournal::Mode::Fixed
                                                     : ChangeJournal::Mode::Suppress,
                                 info.to);
    struct HasherReset
    {
        DocumentP* p;
        explicit HasherReset(DocumentP* dp)
            : p(dp)
        {
            p->hashers.clear();
            ++p->hasherGeneration;
        }
        ~HasherReset()
        {
            p->hashers.clear();
            ++p->hasherGeneration;
        }
    } hasherReset(d);

    for (const auto& [id, name] : deleted) {
        if (DocumentObject* obj = getObjectByID(id)) {
            removeObject(obj->getNameInDocument());
        }
    }

    std::unordered_map<std::string, DocumentObject*> byName;
    std::set<DocumentObject*> createdObjs;
    std::vector<DocumentObject*> touchedObjs;
    std::set<DocumentObject*> touchedSet;
    for (const auto& so : setObjects) {
        DocumentObject* obj = getObjectByID(so.id);
        if (!obj) {
            const Base::Type type = Base::Type::getTypeIfDerivedFrom(
                so.type.c_str(), DocumentObject::getClassTypeId(), true);
            obj = static_cast<DocumentObject*>(type.createInstance());
            if (!obj) {
                throw ChangeSetConflict("cannot create an object of type " + so.type);
            }
            obj->setDocument(this);
            obj->_Id = so.id;  // element names embed the id, so ids must match the sender's
            _addObject(obj,
                       so.name.c_str(),
                       AddObjectOption::UnsetPartialStatus,
                       so.viewType.empty() ? nullptr : so.viewType.c_str());
            if (so.name != obj->getNameInDocument()) {
                throw ChangeSetConflict("object " + so.name + " was created as "
                                        + obj->getNameInDocument());
            }
            d->lastObjectId = std::max(d->lastObjectId, so.id);
            createdObjs.insert(obj);
        }
        byName[so.name] = obj;
    }

    // properties, in the order of the set (ids ascending); within an object Restore() reads them
    // alphabetically, which keeps Part::Feature's Placement/Shape coupling in order
    std::map<DocumentObject*, std::set<std::string>> changedProps;
    ApplyWatch watch;
    for (const auto& so : setObjects) {
        watch.inSet[byName[so.name]].insert(so.props.begin(), so.props.end());
    }
    struct WatchScope
    {
        ApplyWatch* prev;
        explicit WatchScope(ApplyWatch* w)
            : prev(activeWatch)
        {
            activeWatch = w;
        }
        void end()
        {
            activeWatch = prev;
        }
        ~WatchScope() { activeWatch = prev; }
    } watchScope(&watch);
    const auto isCarried = [&watch](const Property* prop) {
        auto it = watch.inSet.find(prop->getContainer());
        return it != watch.inSet.end() && prop->getName() && it->second.count(prop->getName()) > 0;
    };
    ElementLinks elementLinks;
    for (const auto& so : setObjects) {
        if (!createdObjs.count(byName[so.name])) {
            elementLinks.keep(byName[so.name], isCarried);
        }
    }
    {
        Base::XMLReader& reader = *readerPtr;
        std::unordered_map<std::string, const SetObject*> entryByName;
        for (const auto& so : setObjects) {
            entryByName[so.name] = &so;
        }
        reader.clearPartialRestoreDocumentObject();
        reader.readElement("ObjectData");
        const long cnt = reader.getAttribute<long>("Count");
        for (long i = 0; i < cnt; ++i) {
            reader.readElement("Object");
            const std::string name = reader.getName(reader.getAttribute<const char*>("name"));
            auto entryIt = entryByName.find(name);
            auto objIt = byName.find(name);
            if (entryIt == entryByName.end() || objIt == byName.end()) {
                throw Base::RuntimeError("applyChangeSet: ObjectData for unknown object " + name);
            }
            const SetObject& so = *entryIt->second;
            DocumentObject* obj = objIt->second;
            auto& names = changedProps[obj];
            names.insert(so.props.begin(), so.props.end());

            for (const auto& prop : so.removed) {
                clearSheetCell(obj, prop);
                obj->removeDynamicProperty(prop.c_str());
            }
            if (!createdObjs.count(obj)) {
                for (const auto& prop : so.props) {
                    if (const Property* p = obj->getPropertyByName(prop.c_str())) {
                        recordPropertyForUndo(obj, p);
                    }
                }
            }

            // FoamCAD: PropertyExpressionEngine::Restore only adds expressions, so empty it before the set's list arrives
            if (std::find(so.props.begin(), so.props.end(), "ExpressionEngine") != so.props.end()) {
                if (auto* ee = dynamic_cast<PropertyExpressionEngine*>(obj->getPropertyByName("ExpressionEngine"))) {
                    for (const auto& kv : ee->getExpressions()) {
                        ee->setValue(kv.first, std::shared_ptr<Expression>());
                    }
                }
            }
            obj->setStatus(ObjectStatus::Restore, true);
            try {
                obj->Restore(reader);
            }
            catch (const Base::UnicodeError& e) {
                e.reportException();
            }
            catch (const Base::ValueError& e) {
                e.reportException();
            }
            catch (const Base::IndexError& e) {
                e.reportException();
            }
            catch (const Base::RuntimeError& e) {
                e.reportException();
            }
            catch (const Base::XMLAttributeError& e) {
                e.reportException();
            }
            obj->setStatus(ObjectStatus::Restore, false);
            reader.clearPartialRestoreDocumentObject();
            reader.readEndElement("Object");

            if (so.created && !createdObjs.count(obj)) {
                // an object that came back by undo on the sender: drop dynamic properties the
                // sender no longer has
                std::set<std::string> keep(so.props.begin(), so.props.end());
                for (const auto& n : obj->getDynamicPropertyNames()) {
                    if (!keep.count(n)) {
                        obj->removeDynamicProperty(n.c_str());
                    }
                }
            }

            // object status flags travel with the set
            if (so.invalid) {
                d->clearRecomputeLog(obj);
                d->addRecomputeLog(so.error.empty() ? "Error" : so.error, obj);
            }
            else if (obj->testStatus(ObjectStatus::Error)) {
                d->clearRecomputeLog(obj);
                obj->setStatus(ObjectStatus::Error, false);
            }
            if (so.touched && touchedSet.insert(obj).second) {
                touchedObjs.push_back(obj);
            }
        }
        reader.readEndElement("ObjectData");
        reader.readEndElement("Document");

        // FoamCAD: put back what callbacks overwrote (the sender's value, or the replica's previous one)
        watchScope.end();
        for (auto& [prop, image] : watch.images) {
            try {
                // FoamCAD (BUG-3291): a set carries an enumeration's index, and its item list only when the list is
                // custom. A built-in list is derived by the object's callbacks (Hole::onChanged(ThreadType) sets
                // ThreadClass's list), so put back the index on the list the callbacks left, not the stale list.
                auto* en = dynamic_cast<PropertyEnumeration*>(prop);
                auto* was = dynamic_cast<const PropertyEnumeration*>(image.get());
                if (en && was && !was->getEnum().isCustom() && !en->getEnum().isCustom()) {
                    long index = was->getEnum().getInt();
                    if (index < 0 && was->hasEnums() && en->hasEnums()) {
                        // read past the stale list's end, as a normal restore leaves it; an invalid
                        // enumeration keeps its raw index through setEnums()
                        Enumeration probe(was->getEnum());
                        probe.setEnums(en->getEnumVector());
                        index = probe.getInt();
                    }
                    if (index >= 0 && index != en->getValue()) {
                        en->setValue(index);
                    }
                    continue;
                }
                prop->Paste(*image);
            }
            catch (const Base::Exception& e) {
                FC_ERR("Failed to put back " << prop->getName() << ": " << e.what());
            }
        }
        reader.readFiles(*zip);
    }

    // ---- stage D: finalise (the part of afterRestore() that applies) ----
    std::vector<DocumentObject*> objs;
    for (const auto& so : setObjects) {
        objs.push_back(byName[so.name]);
    }
    afterApplyChangeSet(objs, createdObjs, changedProps, touchedSet, opt.rederiveExpressions);
    elementLinks.follow();

    // FoamCAD: Spreadsheet re-creates cell properties while restoring, so repeat the removals once it has settled
    for (const auto& so : setObjects) {
        DocumentObject* obj = byName[so.name];
        for (const auto& prop : so.removed) {
            if (std::find(so.props.begin(), so.props.end(), prop) == so.props.end()) {
                obj->removeDynamicProperty(prop.c_str());
            }
        }
    }

    // ---- stage E: sequence ----
    if (!opt.record && opt.adoptSeq) {
        d->journal.seq = info.to;
    }
    info.nCreated = static_cast<int>(createdObjs.size());
    return info;
}

void Document::afterApplyChangeSet(const std::vector<DocumentObject*>& objs,
                                   const std::set<DocumentObject*>& created,
                                   const std::map<DocumentObject*, std::set<std::string>>& changedProps,
                                   const std::set<DocumentObject*>& touched,
                                   bool rederiveExpressions)
{
    // the properties that were written, per object
    std::map<DocumentObject*, std::vector<Property*>> propMap;
    for (auto obj : objs) {
        std::vector<Property*> all;
        obj->getPropertyList(all);
        auto& props = propMap[obj];
        auto it = changedProps.find(obj);
        for (auto prop : all) {
            if (created.count(obj) || (it != changedProps.end() && prop->getName()
                                       && it->second.count(prop->getName()))) {
                props.push_back(prop);
            }
        }
        for (auto prop : props) {
            try {
                prop->afterRestore();
            }
            catch (const Base::Exception& e) {
                FC_ERR("Failed to restore " << obj->getFullName() << '.' << prop->getName() << ": "
                                            << e.what());
            }
        }
    }

    std::set<DocumentObject*> objSet(objs.begin(), objs.end());
    std::vector<DocumentObject*> sorted;
    try {
        sorted = getDependencyList(objs, DepSort);
    }
    catch (const Base::Exception&) {
        sorted = objs;  // a cycle: finalise in set order
    }

    // Sketches rebuild their solver in onDocumentRestored(): only when what the solver reads changed
    const Base::Type sketchType = Base::Type::fromName("Sketcher::SketchObject");
    const Base::Type templateType = Base::Type::fromName("TechDraw::DrawTemplate");
    static const std::set<std::string> sketchInputs {"Geometry",
                                                      "Constraints",
                                                      "ExternalGeo",
                                                      "ExternalGeometry",
                                                      "Support",
                                                      "AttachmentSupport"};

    for (auto obj : sorted) {
        if (!objSet.count(obj)) {
            continue;
        }
        auto& props = propMap[obj];
        try {
            for (auto prop : props) {
                prop->onContainerRestored();
            }
            // FoamCAD (BUG-2633): a FeaturePython caches its proxy's methods in onChanged(Proxy), which the quiet
            // apply skips (Property::hasSetValue); without it a recompute never calls the proxy's execute() (a
            // Thicken edited on a replica that got the feature by change set kept its old solid) and
            // onDocumentRestored() below never reaches the proxy. A normal restore runs this onChanged.
            for (auto prop : props) {
                if (prop->getName() && std::strcmp(prop->getName(), "Proxy") == 0
                    && prop->isDerivedFrom<PropertyPythonObject>()) {
                    obj->onChanged(prop);
                }
            }
            if (rederiveExpressions) {
                bool touchedByExpr = false;
                auto returnCode =
                    obj->ExpressionEngine.execute(PropertyExpressionEngine::ExecuteOnRestore, &touchedByExpr);
                if (returnCode != DocumentObject::StdReturn) {
                    FC_ERR("Expression engine failed to restore " << obj->getFullName() << ": "
                                                                  << returnCode->Why);
                    d->addRecomputeLog(returnCode);
                }
            }
            bool rebuild = true;
            if (!sketchType.isBad() && obj->isDerivedFrom(sketchType) && !created.count(obj)) {
                rebuild = false;
                for (const auto& n : changedProps.at(obj)) {
                    rebuild = rebuild || sketchInputs.count(n) > 0;
                }
            }
            if (rebuild) {
                obj->onDocumentRestored();
            }
        }
        catch (const Base::Exception& e) {
            d->addRecomputeLog(e.what(), obj);
            FC_ERR("Failed to finish " << obj->getFullName() << ": " << e.what());
        }
        catch (std::exception& e) {
            d->addRecomputeLog(e.what(), obj);
            FC_ERR("Failed to finish " << obj->getFullName() << ": " << e.what());
        }
        catch (...) {
            if (PyErr_Occurred()) {
                PyErr_Print();
                PyErr_Clear();
            }
            d->addRecomputeLog("Unknown exception on applying a change set", obj);
            FC_ERR("Failed to finish " << obj->getFullName() << ": unknown exception");
        }
        if (obj->isValid()) {
            for (auto prop : props) {
                auto link = foam_cast<PropertyLinkBase*>(prop);
                std::string errMsg;
                if (link && link->checkRestore(&errMsg) != 0) {
                    FC_WARN(obj->getFullName() << '.' << prop->getName() << ": " << errMsg);
                }
            }
        }
        if (!touched.count(obj)) {
            obj->purgeTouched();
        }
        // FoamCAD (P24-W6C3): a link's view provider skips every update while its object restores, as Restore() above
        // does; a file restore catches it up in finishRestoring() on this signal. Without it a link that a routed
        // command made or moved drew nothing (assembly_mate_pick: LB was never shown at its placement).
        // FoamCAD (BUG-4078): a TechDraw template draws nothing while it restores (its SVG is empty until then), so
        // a change set that wrote its EditableTexts (Title Block Done, Refresh) left the page without frame and title
        // block; finishRestoring() redraws it.
        if (obj->hasExtension(LinkBaseExtension::getExtensionClassTypeId())
            || (!templateType.isBad() && obj->isDerivedFrom(templateType))) {
            signalFinishRestoreObject(*obj);
        }
    }
}
