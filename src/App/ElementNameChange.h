// SPDX-License-Identifier: LGPL-2.1-or-later
// FoamCAD BUG-5054: follow mapped element names while a shape replaces another one.

#ifndef APP_ELEMENTNAMECHANGE_H
#define APP_ELEMENTNAMECHANGE_H

#include <memory>
#include <set>
#include <string>

#include "FCGlobal.h"
#include "StringHasher.h"

namespace App
{
class DocumentObject;
class Property;
class PropertyContainer;
}

namespace Data
{

class ComplexGeoData;
class ElementMap;

/** In scope while the shape of a property is replaced and the links to its elements are updated.
 *
 * A mapped name holds numbers of strings in a StringHasher ("#11:2;:G;XTR;:H92e:7,E"). The same string can be
 * written with a stray index after its number: up to FoamCAD 1.1.6 the first use of a string gave it the digits
 * at the end of its text as an index ("#2:1" for "g3v1;SKT"), a later use did not ("#2"). A link that kept the
 * one form is followed to the other. What a name stands for is read from the table of the old shape, and no two
 * elements that had different names are ever taken for one.
 *
 * The new shape can have another table: every change set brings its own. The numbers of two tables have nothing to
 * do with each other, so a name is then followed by its full text only, and is missing if that text is not there.
 *
 * Up to FoamCAD 1.1.6 a Part::MultiFuse whose refining merged faces kept the names of the unrefined fuse, so its
 * elements had the names of others (BUG-5115). When such a shape is replaced, none of its names is followed, nor any
 * that was made from them in the shapes built on it: those links are missing by name, and are looked for by geometry.
 */
class AppExport ElementNameChange
{
public:
    ElementNameChange(const App::PropertyContainer* owner,
                      const ComplexGeoData& before,
                      const ComplexGeoData& now);
    ~ElementNameChange();
    ElementNameChange(const ElementNameChange&) = delete;
    ElementNameChange(ElementNameChange&&) = delete;
    ElementNameChange& operator=(const ElementNameChange&) = delete;
    ElementNameChange& operator=(ElementNameChange&&) = delete;

    /// The change in progress (on this thread) of the shape of \c owner, or nullptr.
    static ElementNameChange* of(const App::PropertyContainer* owner);

    enum class Result
    {
        AsIs,     ///< look the name up as it is
        Renamed,  ///< the element has the name \c found now
        Missing   ///< no element has this name now, or two of the old shape have: it must not be followed
    };
    /// \param element The element part of a sub-name: ";<mapped name>.<indexed name>"
    Result follow(const char* element, std::string& found);

    /** No element has the name of \c element any more: was it made one with others?
     *
     * If one element of the new shape has all of it, whichever part it was, that gets this name as well: the link
     * holds on to it, and is back on its own element when they part. Not if two have something of it.
     */
    bool merged(const char* element);

    /// Properties whose links have the names of the new shape already
    std::set<const App::Property*> upToDate;

    /// Does this shape have the names of others? It has names for more faces or edges than it has then.
    static bool isMisnamed(const ComplexGeoData& shape);
    /// The shape of \c feature is misnamed and is about to be replaced: do not follow its names, here and in what is
    /// built on it, until each of those has got its next shape.
    static void distrust(App::DocumentObject* feature);
    static bool isDistrusted(const App::PropertyContainer* owner);
    /// \c owner has got its next shape
    static void trust(const App::PropertyContainer* owner);

    /// The names of \c shape with the numbers the strings have in \c table, which gets those it does not have yet
    static std::shared_ptr<ElementMap> inTable(const ComplexGeoData& shape, const App::StringHasherRef& table);

private:
    struct Private;
    std::unique_ptr<Private> d;
};

}  // namespace Data

#endif
