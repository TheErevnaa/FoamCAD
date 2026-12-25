// SPDX-License-Identifier: LGPL-2.1-or-later
// FoamCAD BUG-5054: follow mapped element names while a shape replaces another one.

#include <algorithm>
#include <cctype>
#include <cstring>
#include <functional>
#include <map>
#include <set>
#include <sstream>
#include <unordered_map>
#include <vector>

#include "ComplexGeoData.h"
#include "Document.h"
#include "DocumentObject.h"
#include "DocumentObserver.h"
#include "ElementMap.h"
#include "ElementNameChange.h"
#include "ElementNamingUtils.h"

namespace
{

using App::StringHasher;
using App::StringID;

/** The number of the string (data, postfix) in the table names are written for, 0 if there is none.
 * \c sid is the string where it is read from, and \c index the one its number has in the name. If that table has no
 * string with a number, \c sid is nullptr and \c index is the number.
 */
using Lookup =
    std::function<long(const StringID* sid, const QByteArray& data, const QByteArray& postfix, long index)>;

/// Position after the hex digits that start at \c pos
int skipHex(const QByteArray& text, int pos)
{
    while (pos < text.size() && std::isxdigit(static_cast<unsigned char>(text[pos])) != 0) {
        ++pos;
    }
    return pos;
}

/// The number at \c pos ("#1a" or "#1a:2") ends before the returned position; \c pos + 1 if there is none
int skipNumber(const QByteArray& text, int pos)
{
    int end = skipHex(text, pos + 1);
    if (end > pos + 1 && end < text.size() && text[end] == ':') {
        const int next = skipHex(text, end + 1);
        end = next > end + 1 ? next : end;
    }
    return end;
}

/// Is an index after the number of \c sid its own, or that of the number its text starts with?
bool isCut(const StringID& sid)
{
    return !sid.isIndexed() && sid.data().startsWith('#') && sid.data().endsWith(':');
}

/** Writes names again, with the numbers another table has for the same strings and without stray indexes.
 *
 * Only what a string says counts, down to the strings it refers to; a number is never compared.
 */
class NameWriter
{
public:
    NameWriter(const StringHasher& table, Lookup lookup)
        : from(table)
        , lookup(std::move(lookup))
    {}

    /// (place in the text read, added characters) of each number
    using Grown = std::vector<std::pair<int, int>>;

    /// \return false if a string is in no table: \c out is no name then
    bool text(const QByteArray& in, std::string& out)
    {
        Grown grown;
        return text(in, out, grown);
    }

    /// \c grown: the numbers in the text before \c in, with negative places; those of \c in are added
    bool text(const QByteArray& in, std::string& out, Grown& grown)
    {
        int pos = 0;
        while (pos < in.size()) {
            int end = pos + 1;
            if (in[pos] == '#' && (end = skipNumber(in, pos)) > pos + 1) {
                std::string token;
                if (!number(StringID::fromString(in.mid(pos, end - pos)), token)) {
                    return false;
                }
                out += token;
                grown.emplace_back(pos, static_cast<int>(token.size()) - (end - pos));
            }
            else if (std::strncmp(in.constData() + pos, Data::POSTFIX_TAG, Data::POSTFIX_TAG_SIZE) == 0) {
                // ";:H<tag>:<length of the text before it, back to the source name>,<type>"
                end = pos + static_cast<int>(Data::POSTFIX_TAG_SIZE);
                end = skipHex(in, end < in.size() && in[end] == '-' ? end + 1 : end);
                int last = end < in.size() && in[end] == ':' ? skipHex(in, end + 1) : end;
                out.append(in.constData() + pos, end - pos);
                if (last > end + 1) {
                    int length = in.mid(end + 1, last - end - 1).toInt(nullptr, 16);
                    int start = pos - length;
                    for (const auto& [place, added] : grown) {
                        length += place >= start ? added : 0;
                    }
                    out += ':' + QByteArray::number(length, 16).toStdString();
                    end = last;
                }
            }
            else {
                out += in[pos];
            }
            pos = end;
        }
        return true;
    }

    bool number(const StringID::IndexID& id, std::string& out)
    {
        auto [it, isNew] = done.try_emplace({id.id, id.index});
        if (isNew) {
            write(id, it->second);  // map: the place stays valid while more are added
        }
        out += it->second;
        return !it->second.empty();
    }

private:
    static std::string token(long id, int index)
    {
        std::ostringstream ss;
        ss << '#' << std::hex << id;
        if (index != 0) {
            ss << ':' << index;
        }
        return ss.str();
    }

    /// Does an index after this number belong to it?
    bool hasIndex(long id) const
    {
        auto ref = from.getID(id);
        return ref
            && (ref.deref().isIndexed()
                || (isCut(ref.deref()) && hasIndex(StringID::fromString(ref.deref().data(), false).id)));
    }

    void write(const StringID::IndexID& id, std::string& out)
    {
        auto ref = from.getID(id.id);
        if (!ref) {
            if (long found = lookup(nullptr, {}, {}, id.id)) {
                out = token(found, id.index);
            }
            return;
        }
        const StringID& sid = ref.deref();
        int index = 0;
        QByteArray data = sid.data();
        std::string postfix;
        if (!sid.isHashed() && !sid.isBinary()) {
            std::string raw;
            Grown grown;
            int size = data.size();
            if (sid.isIndexed()) {
                index = id.index;
            }
            else if (isCut(sid)) {
                data.chop(1);
                StringID::IndexID inner = StringID::fromString(data);
                inner.index = id.index;
                if (inner.id <= 0 || !number(inner, raw)) {
                    return;
                }
                inner = StringID::fromString(raw.c_str());
                size += QByteArray::number(id.index, 16).size();
                grown.emplace_back(0, static_cast<int>(raw.size()) - size);
                index = inner.index;
                const bool keep = hasIndex(StringID::fromString(data).id);
                data = raw.substr(0, raw.find(':')).c_str();
                if (keep) {
                    data += ':';
                }
            }
            else {
                if (!text(data, raw, grown)) {
                    return;
                }
                data = raw.c_str();
            }
            for (auto& number : grown) {
                number.first -= size;
            }
            if (!text(sid.isPostfixEncoded() ? sid.relatedIDs()[0].deref().data() : sid.postfix(), postfix, grown)) {
                return;
            }
        }
        if (long found = lookup(&sid, data, postfix.c_str(), index)) {
            out = token(found, index);
        }
    }

    const StringHasher& from;
    Lookup lookup;
    std::map<std::pair<long, int>, std::string> done;
};

/// Writes names again for another table and enters the strings it does not have yet.
class NameMover
{
public:
    NameMover(const StringHasher& from, StringHasher& to)
        : from(from)
        , to(to)
        , writer(from, [this](const StringID* sid, const QByteArray& data, const QByteArray& postfix, long index) {
            return sid ? enter(*sid, data, postfix, static_cast<int>(index)) : enterLost(index);
        })
    {}

    void move(Data::MappedName& name, Data::ElementIDRefs& sids)
    {
        std::string text;
        std::string data;
        writer.text(name.toBytes(), text);
        writer.text(name.dataBytes(), data);
        if (text.compare(0, data.size(), data) == 0) {
            // a name with a postfix becomes another string than the same text without one, see getID()
            name = Data::MappedName(Data::MappedName(data), text.c_str() + data.size());
        }
        else {
            name = Data::MappedName(text);
        }
        sids = moved(sids);
        // every string of the name has to be saved with it
        const QByteArray now = name.toBytes();
        for (int pos = now.indexOf('#'); pos >= 0; pos = now.indexOf('#', pos + 1)) {
            const auto id = StringID::fromString(now.mid(pos, skipNumber(now, pos) - pos));
            const auto known = std::any_of(sids.begin(), sids.end(), [&id](const App::StringIDRef& sid) {
                return sid.value() == id.id;
            });
            if (id.id > 0 && !known) {
                sids.push_back(to.getID(id.id, id.index));
            }
        }
    }

private:
    Data::ElementIDRefs moved(const Data::ElementIDRefs& sids, int skip = 0)
    {
        Data::ElementIDRefs res;
        for (int i = skip; i < sids.size(); ++i) {
            std::string token;
            if (sids[i] && sids[i].deref().getHasher() == &from
                && writer.number({sids[i].value(), sids[i].getIndex()}, token)) {
                const auto id = StringID::fromString(token.c_str());
                res.push_back(to.getID(id.id, id.index));
            }
        }
        return res;
    }

    long enter(const StringID& sid, const QByteArray& data, const QByteArray& postfix, int index)
    {
        if (!sid.isPostfixed()) {
            // the text of a hashed string is a hash already
            const bool binary = sid.isBinary() || sid.isHashed();
            return to.getID(data, binary ? StringHasher::Option::Binary : StringHasher::Option::None).value();
        }
        // getID() takes the text and the index apart again; which index it is does not matter for the string
        std::ostringstream head;
        head << data.constData();
        if (sid.isIndexed()) {
            head << (index != 0 ? index : 1);
        }
        else if (data.startsWith('#') && data.endsWith(':')) {
            head << std::hex << (index != 0 ? index : 1);
        }
        // and it makes these two related strings itself
        const int own = (sid.isPostfixEncoded() ? 1 : 0) + (sid.isIndexed() ? 1 : 0);
        return to
            .getID(Data::MappedName(Data::MappedName(head.str()), postfix.constData()), moved(sid.relatedIDs(), own))
            .value();
    }

    /// Up to 1.1.6 a shape could get names with numbers of two tables: such a number must not mean another string now
    long enterLost(long id)
    {
        std::ostringstream ss;
        ss << '?' << std::hex << id;
        return to.getID(ss.str().c_str()).value();
    }

    const StringHasher& from;
    StringHasher& to;
    NameWriter writer;
};

/// Finds out whether a name holds a stray index; much cheaper than writing it again.
class StrayFinder
{
public:
    explicit StrayFinder(const StringHasher& table)
        : from(table)
    {}

    bool text(const QByteArray& in)
    {
        for (int pos = in.indexOf('#'); pos >= 0; pos = in.indexOf('#', pos + 1)) {
            int end = skipHex(in, pos + 1);
            bool index = end + 1 < in.size() && in[end] == ':' && skipHex(in, end + 1) > end + 1;
            if (end > pos + 1 && number(in.mid(pos + 1, end - pos - 1).toLong(nullptr, 16), index)) {
                return true;
            }
        }
        return false;
    }

private:
    bool number(long id, bool index)
    {
        auto [it, isNew] = done.try_emplace(id * 2 + (index ? 1 : 0), false);
        if (!isNew) {
            return it->second;
        }
        bool stray = false;
        if (auto ref = from.getID(id)) {
            const StringID& sid = ref.deref();
            if (!sid.isHashed() && !sid.isBinary()) {
                stray = text(sid.postfix());
                if (!stray && isCut(sid)) {
                    stray = number(sid.data().mid(1, sid.data().size() - 2).toLong(nullptr, 16), index);
                }
                else if (!stray && !sid.isIndexed()) {
                    stray = index || text(sid.data());
                }
            }
        }
        done[id * 2 + (index ? 1 : 0)] = stray;
        return stray;
    }

    const StringHasher& from;
    std::unordered_map<long, bool> done;
};

/// Finds out whether a name was made from an element of one of some objects (";:H<tag>" anywhere in its full text).
class TagFinder
{
public:
    TagFinder(const StringHasher& table, const std::set<long>& tags)
        : from(table)
        , tags(tags)
    {}

    bool text(const QByteArray& in)
    {
        for (int pos = in.indexOf(Data::POSTFIX_TAG); pos >= 0; pos = in.indexOf(Data::POSTFIX_TAG, pos + 1)) {
            const int start = pos + static_cast<int>(Data::POSTFIX_TAG_SIZE);
            const int digits = start < in.size() && in[start] == '-' ? start + 1 : start;
            if (tags.count(in.mid(digits, skipHex(in, digits) - digits).toLong(nullptr, 16)) != 0) {
                return true;
            }
        }
        for (int pos = in.indexOf('#'); pos >= 0; pos = in.indexOf('#', pos + 1)) {
            const int end = skipHex(in, pos + 1);
            if (end > pos + 1 && number(in.mid(pos + 1, end - pos - 1).toLong(nullptr, 16))) {
                return true;
            }
        }
        return false;
    }

private:
    bool number(long id)
    {
        auto [it, isNew] = done.try_emplace(id, false);
        if (!isNew) {
            return it->second;
        }
        bool found = true;  // a text nobody can read is not relied on
        if (auto ref = from.getID(id)) {
            const StringID& sid = ref.deref();
            if (!sid.isHashed() && !sid.isBinary()) {
                found = text(sid.data()) || text(sid.postfix());
            }
        }
        done[id] = found;
        return found;
    }

    const StringHasher& from;
    const std::set<long>& tags;
    std::unordered_map<long, bool> done;
};

/** Reads from a name which elements its element was made of (BUG-5115).
 *
 * A boolean, a refine, a round or a shell only changes a face, or makes one of several: it stays "the same" then. Whatever
 * was made in another way (a face from an edge, say) is an original itself.
 */
class OriginReader
{
public:
    /// Original -> the pieces of it
    using Origins = std::map<std::string, std::set<std::string>>;

    /// \c table: none if the names are plain text, as those of a fuse of plain boxes
    explicit OriginReader(const StringHasher* table)
        : from(table)
    {}

    /// \return false if a number in the text cannot be read
    bool writeOut(const QByteArray& in, std::string& out) const
    {
        for (int pos = 0; pos < in.size();) {
            int end = pos + 1;
            if (in[pos] == '#' && (end = skipNumber(in, pos)) > pos + 1) {
                QByteArray text = in.mid(pos, end - pos);
                if (!expand(text) || !writeOut(text, out)) {
                    return false;
                }
            }
            else if (in[pos] == ':' && pos > 0 && in[pos - 1] != ';' && skipHex(in, pos + 1) > pos + 1) {
                end = skipHex(in, pos + 1);  // ";:H<tag>:<length>,<type>"
            }
            else {
                out += in[pos];
            }
            pos = end;
        }
        return true;
    }

    /// \c type: 'F', 'E' or 'V'
    void read(const QByteArray& name, char type, Origins& out)
    {
        done.clear();
        collect(name, {}, {}, type, out);
    }

private:
    /// \c path: the objects the element came through; \c piece: the name of the piece that is being read
    void collect(QByteArray text, const std::string& path, const std::string& piece, char type, Origins& out)
    {
        if (!expand(text) || !done.emplace(path, text.toStdString()).second) {
            return;
        }
        if (text.startsWith('(')) {  // "(name|name)"
            int depth = 0;
            for (int pos = 0, start = 1; pos < text.size(); ++pos) {
                depth += text[pos] == '(' ? 1 : text[pos] == ')' ? -1 : 0;
                if ((depth == 1 && text[pos] == '|') || depth == 0) {
                    collect(text.mid(start, pos - start), path, {}, type, out);
                    start = pos + 1;
                }
            }
            return;
        }
        long tag = 0;
        int size = 0;
        char kind = 0;
        const int end = Data::MappedName(text.constData(), text.size())
                            .findTagInElementName(&tag, &size, nullptr, &kind, false, false);
        if (end < 0) {
            out[path + '/' + text.toStdString()].insert(piece);
            return;
        }
        if (kind != type) {
            return;
        }
        std::ostringstream inner;
        inner << path;
        const std::string step = ',' + QByteArray::number(qlonglong(tag), 16).toStdString();
        if (tag != 0 && (path.size() < step.size() || path.compare(path.size() - step.size(), step.size(), step) != 0)) {
            inner << step;
        }
        const QByteArray source = text.left(size);
        const QByteArray change = text.mid(size, end - size);
        QByteArray others;
        QByteArray op;
        if (change.isEmpty()) {
            collect(source, inner.str(), piece, type, out);
        }
        else if (isModified(change, others, op)) {
            const bool refined = op == ";RFI";  // of the shape the object has made itself
            collect(source, refined ? path : inner.str(), refined ? piece : text.toStdString(), type, out);
            if (!others.isEmpty()) {
                collect(others, path, {}, type, out);
            }
        }
        else if (change.startsWith(";K")) {  // one of the others, and which piece of it; not above 0: made from it
            if (change.mid(2).toInt() > 0) {
                collect(source, inner.str(), text.toStdString(), type, out);
            }
        }
        else {
            out[path + '/' + text.toStdString()].insert(piece);
        }
    }

    /// ";:M<which piece>(<other sources>);<operation>"
    static bool isModified(const QByteArray& change, QByteArray& others, QByteArray& op)
    {
        if (!change.startsWith(Data::POSTFIX_MOD)) {
            return false;
        }
        int pos = 3;
        while (pos < change.size() && std::isdigit(static_cast<unsigned char>(change[pos])) != 0) {
            ++pos;
        }
        int end = pos;
        if (pos < change.size() && change[pos] == '#') {
            end = skipNumber(change, pos);
        }
        else if (pos < change.size() && change[pos] == '(') {
            end = change.lastIndexOf(')') + 1;
        }
        others = change.mid(pos, end - pos);
        op = change.mid(end);
        return op == ";FUS" || op == ";CUT" || op == ";CMN" || op == ";RFI" || op == ";FLT" || op == ";CHF"
            || op == ";THK";
    }

    /// \return false if \c text is the number of a string nobody can read
    bool expand(QByteArray& text) const
    {
        while (text.startsWith('#') && skipNumber(text, 0) == text.size()) {
            const auto id = StringID::fromString(text);
            const auto ref = from ? from->getID(id.id) : App::StringIDRef();
            if (!ref || ref.deref().isHashed() || ref.deref().isBinary()) {
                return false;
            }
            text = ref.deref().dataToText(id.index).c_str();
        }
        return true;
    }

    const StringHasher* from;
    std::set<std::pair<std::string, std::string>> done;
};

/// An object whose shape was made from misnamed ones, and the tags of those
struct Distrusted
{
    App::DocumentObjectWeakPtrT object;
    std::set<long> tags;
};

std::map<const App::PropertyContainer*, Distrusted>& distrustedObjects()
{
    static auto objects = new std::map<const App::PropertyContainer*, Distrusted>;  // never destroyed: used until exit
    return *objects;
}

const Distrusted* findDistrusted(const App::PropertyContainer* owner)
{
    const auto it = distrustedObjects().find(owner);
    return it == distrustedObjects().end() || it->second.object.expired() ? nullptr : &it->second;
}

}  // namespace

using namespace Data;

struct ElementNameChange::Private
{
    const App::PropertyContainer* owner;
    const ComplexGeoData& beforeShape;
    const ComplexGeoData& nowShape;
    ElementNameChange* outer;
    bool opened = false;
    ElementMapPtr before;
    ElementMapPtr now;
    App::StringHasherRef table;     ///< of the old shape
    App::StringHasherRef nowTable;  ///< of the new one, mostly the same
    std::unique_ptr<NameWriter> writer;
    bool twinsRead = false;
    /// Old names that differ from another one in stray indexes only, each with those others
    std::map<MappedName, std::vector<MappedName>> twins;
    /// Every string once, under a number of its own, whichever table it is in and whether or not it has a postfix there
    std::map<QByteArray, long> strings;
    /// The new names written with these numbers
    using Names = std::unordered_map<std::string, std::vector<MappedElement>>;
    std::unique_ptr<Names> nowNames;
    /// BUG-5115: the misnamed objects whose names the old shape holds
    std::set<long> misnamed;
    std::unique_ptr<TagFinder> tagFinder;

    /// What the elements of one type were made of
    using Origins = std::map<IndexedName, OriginReader::Origins>;
    std::map<char, std::pair<Origins, Origins>> origins;

    static Origins readOrigins(const ElementMap& map, OriginReader& reader, char type)
    {
        Origins res;
        for (const auto& element : map.getAll()) {
            if (element.index.getType()[0] == type) {
                reader.read(element.name.toBytes(), type, res[element.index]);
            }
        }
        return res;
    }

    /// The elements that have something of one of these
    static std::vector<const Origins::value_type*> holders(const Origins& all, const OriginReader::Origins& wanted)
    {
        std::vector<const Origins::value_type*> res;
        for (const auto& element : all) {
            if (std::any_of(wanted.begin(), wanted.end(), [&element](const auto& origin) {
                    return element.second.count(origin.first) != 0;
                })) {
                res.push_back(&element);
            }
        }
        return res;
    }

    /// A shape that was only moved has the map it had
    bool isRenamed() const
    {
        return beforeShape.elementMap() != nowShape.elementMap();
    }

    bool isMisnamed(const MappedName& name)
    {
        if (misnamed.empty()) {
            return false;
        }
        const auto feature = foam_cast<const App::DocumentObject*>(owner);
        if (!feature || !beforeShape.Hasher || misnamed.count(feature->getID()) != 0) {
            return true;
        }
        if (!tagFinder) {
            tagFinder = std::make_unique<TagFinder>(*beforeShape.Hasher, misnamed);
        }
        return tagFinder->text(name.toBytes());
    }

    /// Only when a link asks: most shapes have none, and a map may have to be built for it
    bool open()
    {
        if (!opened) {
            opened = true;
            before = beforeShape.elementMap();
            now = nowShape.elementMap();
            if (before && now && before != now && beforeShape.Hasher && nowShape.Hasher) {
                table = beforeShape.Hasher;
                nowTable = nowShape.Hasher;
            }
        }
        return table;
    }

    NameWriter plainWriter(const StringHasher& from)
    {
        return NameWriter(from, [this](const StringID* sid, const QByteArray& data, const QByteArray& postfix, long) {
            return sid ? strings.try_emplace(data + postfix, static_cast<long>(strings.size()) + 1).first->second : 0L;
        });
    }

    Names plainNames(const ElementMap& map, const StringHasher& from)
    {
        Names res;
        NameWriter plain = plainWriter(from);
        for (const auto& element : map.getAll()) {
            std::string name;
            if (plain.text(element.name.toBytes(), name)) {
                res[name].push_back(element);
            }
        }
        return res;
    }

    /// The names with every number written out, and without the lengths in them: those count the numbers
    static Names fullNames(const ElementMap& map, const StringHasher* from)
    {
        Names res;
        OriginReader reader(from);
        for (const auto& element : map.getAll()) {
            std::string name;
            if (reader.writeOut(element.name.toBytes(), name)) {
                res[name].push_back(element);
            }
        }
        return res;
    }

    /// The old shape has no table, as a fuse of plain boxes had up to 1.1.6, and the new one has (BUG-5115)
    bool followPlain(const MappedName& name, std::string& found)
    {
        if (!nowNames) {
            nowNames = std::make_unique<Names>(fullNames(*now, &*nowShape.Hasher));
            for (const auto& [text, group] : fullNames(*before, nullptr)) {
                if (group.size() != 1) {
                    nowNames->erase(text);
                }
            }
        }
        std::string text;
        OriginReader(nullptr).writeOut(name.toBytes(), text);
        auto it = nowNames->find(text);
        if (it == nowNames->end() || it->second.size() != 1) {
            return false;
        }
        found = it->second.front().name.toString();
        return true;
    }

    /// The new shape has another table
    Result followText(const MappedName& name, std::string& found)
    {
        std::string text;
        if (!writer->text(name.toBytes(), text) || !now->find(MappedName(text))) {
            // Not under the name a new string gets: the names of the new shape can hold stray indexes.
            if (!nowNames) {
                nowNames = std::make_unique<Names>(plainNames(*now, *nowTable));
            }
            text.clear();
            if (!plainWriter(*table).text(name.toBytes(), text)) {
                return Result::Missing;
            }
            auto it = nowNames->find(text);
            if (it == nowNames->end() || it->second.size() != 1) {
                return Result::Missing;
            }
            text = it->second.front().name.toString();
        }
        readTwins();
        if (twins.count(name) != 0) {
            return Result::Missing;
        }
        found = text;
        return Result::Renamed;
    }

    void readTwins()
    {
        if (twinsRead) {
            return;
        }
        twinsRead = true;
        StrayFinder finder(*table);
        bool stray = false;
        for (const auto& element : before->getAll()) {
            stray = stray || finder.text(element.name.toBytes());
        }
        if (!stray) {
            return;
        }
        for (const auto& [name, group] : plainNames(*before, *table)) {
            for (const auto& element : group) {
                for (const auto& other : group) {
                    if (!(other.index == element.index)) {
                        twins[element.name].push_back(other.name);
                    }
                }
            }
        }
    }
};

static thread_local ElementNameChange* currentChange = nullptr;

ElementNameChange::ElementNameChange(const App::PropertyContainer* owner,
                                     const ComplexGeoData& before,
                                     const ComplexGeoData& now)
    : d(new Private {owner, before, now, currentChange})
{
    if (const auto distrusted = findDistrusted(owner); distrusted && d->isRenamed()) {
        d->misnamed = distrusted->tags;
    }
    currentChange = this;
}

ElementNameChange::~ElementNameChange()
{
    currentChange = d->outer;
    const auto feature = d->misnamed.empty() ? nullptr : foam_cast<const App::DocumentObject*>(d->owner);
    if (feature && feature->getDocument() && !feature->getDocument()->isApplyingChangeSet()) {
        trust(d->owner);
    }
}

bool ElementNameChange::isMisnamed(const ComplexGeoData& shape)
{
    const auto map = shape.elementMap();
    const auto hasTooMany = [&](const char* type) {
        return bool(map->find(IndexedName(type, static_cast<int>(shape.countSubElements(type)) + 1)));
    };
    return map && (hasTooMany("Face") || hasTooMany("Edge"));
}

void ElementNameChange::distrust(App::DocumentObject* feature)
{
    auto objects = feature->getInListEx(true);
    objects.insert(feature);
    auto& all = distrustedObjects();
    for (auto it = all.begin(); it != all.end();) {
        it = it->second.object.expired() ? all.erase(it) : std::next(it);
    }
    for (auto object : objects) {
        all.try_emplace(object, Distrusted {App::DocumentObjectWeakPtrT(object), {}})
            .first->second.tags.insert(feature->getID());
    }
}

bool ElementNameChange::isDistrusted(const App::PropertyContainer* owner)
{
    return findDistrusted(owner) != nullptr;
}

void ElementNameChange::trust(const App::PropertyContainer* owner)
{
    distrustedObjects().erase(owner);
}

ElementNameChange* ElementNameChange::of(const App::PropertyContainer* owner)
{
    for (auto change = currentChange; change; change = change->d->outer) {
        if (change->d->owner == owner) {
            return change;
        }
    }
    return nullptr;
}

ElementNameChange::Result ElementNameChange::follow(const char* element, std::string& found)
{
    const char* mapped = isMappedElement(element);
    if (!mapped) {
        return Result::AsIs;
    }
    const char* dot = std::strchr(mapped, '.');
    const MappedName name(mapped, dot ? static_cast<int>(dot - mapped) : -1);
    if (d->isMisnamed(name)) {
        return Result::Missing;
    }
    if (!d->open()) {
        const bool given = d->before && d->now && d->before != d->now && !d->beforeShape.Hasher && d->nowShape.Hasher;
        return given && d->before->find(name) && !d->now->find(name) && d->followPlain(name, found) ? Result::Renamed
                                                                                                  : Result::AsIs;
    }
    const bool sameTable = d->table == d->nowTable;
    if (!d->before->find(name)) {
        // Not an element of the old shape: nothing is known about it, and its numbers are not those of another table.
        return sameTable ? Result::AsIs : Result::Missing;
    }
    if (!d->writer) {
        d->writer = std::make_unique<NameWriter>(
            *d->table,
            [this](const StringID* sid, const QByteArray& data, const QByteArray& postfix, long) {
                if (!sid) {
                    return 0L;
                }
                long found = d->nowTable->find(data, postfix).value();
                if (found == 0 && sid->isPostfixEncoded()) {
                    // a table read from a file has the postfix as text, a string made since has its number
                    if (const long encoded = d->nowTable->find(postfix, {}).value()) {
                        found = d->nowTable->find(data, '#' + QByteArray::number(qlonglong(encoded), 16)).value();
                    }
                }
                return found;
            });
    }
    if (!sameTable) {
        return d->followText(name, found);
    }
    std::string plain;
    if (!d->writer->text(name.toBytes(), plain)) {
        return Result::AsIs;
    }
    const MappedName plainName(plain);
    if (d->now->find(name) ? !(plainName == name) : !d->now->find(plainName)) {
        return Result::AsIs;  // still there with its stray index, or gone
    }
    // The name to be used has no stray index: another old element may have it now.
    d->readTwins();
    auto it = d->twins.find(name);
    if (it != d->twins.end()) {
        for (const auto& other : it->second) {
            if (!d->now->find(other) || other == plainName) {
                return Result::Missing;
            }
        }
    }
    if (plainName == name) {
        return Result::AsIs;
    }
    found = plain;
    return Result::Renamed;
}

bool ElementNameChange::merged(const char* element)
{
    const char* mapped = isMappedElement(element);
    if (!mapped) {
        return false;
    }
    const char* dot = std::strchr(mapped, '.');
    const MappedName name(mapped, dot ? static_cast<int>(dot - mapped) : -1);
    d->open();
    const auto& table = d->beforeShape.Hasher;
    if (d->isMisnamed(name) || !d->before || !d->now || d->before == d->now
        || (table && table != d->nowShape.Hasher)) {
        return false;  // a shape with another table brings the names of its links
    }
    ElementIDRefs sids;
    const IndexedName old = d->before->find(name, &sids);
    if (!old || d->now->find(name)) {
        return false;
    }
    const char type = old.getType()[0];
    OriginReader reader(d->nowShape.Hasher);
    auto [it, isNew] = d->origins.try_emplace(type);
    auto& [were, are] = it->second;
    if (isNew) {
        were = Private::readOrigins(*d->before, reader, type);
        are = Private::readOrigins(*d->now, reader, type);
    }
    OriginReader::Origins wanted;
    reader.read(name.toBytes(), type, wanted);
    const auto found = Private::holders(are, wanted);
    if (found.size() != 1) {
        return false;
    }
    const auto& all = found.front()->second;
    const bool hasAll = std::all_of(wanted.begin(), wanted.end(), [&all](const auto& origin) {
        return all.count(origin.first) != 0;
    });
    const auto holders = Private::holders(were, wanted);
    const auto wasMerged = [&]() { return holders.size() == 1 && holders.front()->second.size() > wanted.size(); };
    if (!hasAll || (all.size() == wanted.size() && wanted.size() == 1 && !wasMerged())) {
        return false;  // neither made of several nor on its own again: only changed, or what is left of it
    }
    if (holders.size() > 1) {
        // the link was on one piece of several: none of them may be gone
        for (const auto& origin : wanted) {
            std::set<std::string> pieces;
            for (const auto holder : holders) {
                const auto part = holder->second.find(origin.first);
                if (part != holder->second.end()) {
                    pieces.insert(part->second.begin(), part->second.end());
                }
            }
            if (all.at(origin.first).size() < pieces.size()) {
                return false;
            }
        }
    }
    d->now->setElementName(found.front()->first, name, 0, &sids);
    return true;
}

std::shared_ptr<ElementMap> ElementNameChange::inTable(const ComplexGeoData& shape, const App::StringHasherRef& table)
{
    ElementMapPtr map = shape.elementMap();
    if (!map || !shape.Hasher || !table || shape.Hasher == table) {
        return map;
    }
    auto res = std::make_shared<ElementMap>();
    res->hasher = table;
    NameMover mover(*shape.Hasher, *table);
    std::set<IndexedName> done;
    for (const auto& element : map->getAll()) {
        if (!done.insert(element.index).second) {
            continue;  // findAll() gives every name of an element
        }
        for (auto& [name, sids] : map->findAll(element.index)) {
            mover.move(name, sids);
            res->setElementName(element.index, name, shape.Tag, &sids);
        }
    }
    return res;
}
