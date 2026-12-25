// SPDX-License-Identifier: LGPL-2.1-or-later

/****************************************************************************
 *   This file is part of FoamCAD, a modified version of FreeCAD.           *
 *                                                                          *
 *   FoamCAD is free software: you can redistribute it and/or modify it     *
 *   under the terms of the GNU Lesser General Public License as            *
 *   published by the Free Software Foundation, either version 2.1 of the   *
 *   License, or (at your option) any later version.                        *
 ***************************************************************************/

#include <algorithm>
#include <atomic>
#include <map>
#include <mutex>
#include <string>
#include <type_traits>
#include <vector>

#include "Application.h"
#include "Document.h"
#include "PropertyContainer.h"
#include "PropertyStandard.h"
#include "SavedValues.h"

using namespace App;

namespace
{
struct Entry
{
    std::unique_ptr<Property> own;
    std::unique_ptr<Property> shown;
    std::unique_ptr<Property> value;  // what the last Save() was given
};

struct Store
{
    std::map<const PropertyContainer*, std::map<std::string, Entry>> entries;
    // Values Save() was given and that are replaced since: a colour or material list is written later (SaveDocFile),
    // in a sliced copy several turns later, so they stay here until no copy is being written.
    std::vector<std::unique_ptr<Property>> written;
    std::mutex mutex;  // containers are also destroyed in worker threads
    std::atomic<bool> used {false};

    void keep(std::unique_ptr<Property>& value)
    {
        if (value) {
            written.push_back(std::move(value));
        }
    }
};

Store& store()
{
    static auto* instance = new Store;  // never destroyed: containers outlive the statics at exit
    return *instance;
}

bool sameMaterial(const Material& a, const Material& b)
{
    // Material's == takes two materials of one library card for equal, whatever their colours
    return a == b && a.shininess == b.shininess && a.transparency == b.transparency
        && a.ambientColor == b.ambientColor && a.diffuseColor == b.diffuseColor
        && a.specularColor == b.specularColor && a.emissiveColor == b.emissiveColor;
}

bool same(const Property& a, const Property& b)
{
    if (a.getTypeId() != b.getTypeId()) {
        return false;
    }
    if (const auto* list = dynamic_cast<const PropertyMaterialList*>(&a)) {
        const auto& left = list->getValues();
        const auto& right = static_cast<const PropertyMaterialList&>(b).getValues();
        return std::equal(left.begin(), left.end(), right.begin(), right.end(), sameMaterial);
    }
    if (const auto* one = dynamic_cast<const PropertyMaterial*>(&a)) {
        return sameMaterial(one->getValue(), static_cast<const PropertyMaterial&>(b).getValue());
    }
    return a.isSame(b);
}

std::vector<Material>
mergedFaces(const std::vector<Material>& live, const std::vector<Material>& own, const std::vector<Material>& shown)
{
    if (live.empty() || live.size() != shown.size() || (own.size() != 1 && own.size() != live.size())) {
        return live.size() == 1 ? live : own;  // one new look for the body; else it has other faces by now
    }
    std::vector<Material> out = own;
    out.resize(live.size(), own.front());
    const std::vector<Material> before = out;
    auto term = [&](auto member) {
        // The display's own values are never the user's: an edit that renumbers the faces moves them to others.
        std::vector<std::decay_t<decltype(live[0].*member)>> painted;
        for (std::size_t i = 0; i < live.size(); ++i) {
            const auto& value = shown[i].*member;
            if (!(value == before[i].*member) && std::find(painted.begin(), painted.end(), value) == painted.end()) {
                painted.push_back(value);
            }
        }
        for (std::size_t i = 0; i < live.size(); ++i) {
            const auto& value = live[i].*member;
            if (!(value == shown[i].*member) && std::find(painted.begin(), painted.end(), value) == painted.end()) {
                out[i].*member = value;
            }
        }
    };
    term(&Material::ambientColor);
    term(&Material::diffuseColor);
    term(&Material::specularColor);
    term(&Material::emissiveColor);
    term(&Material::shininess);
    term(&Material::transparency);
    term(&Material::image);
    term(&Material::imagePath);
    term(&Material::uuid);
    return out;
}
}  // namespace

std::unique_ptr<Property> SavedValues::merged(const Property& live, const Property& own, const Property& shown)
{
    if (same(live, shown)) {
        return std::unique_ptr<Property>(own.Copy());
    }
    std::unique_ptr<Property> out(live.Copy());
    if (auto* list = dynamic_cast<PropertyMaterialList*>(out.get())) {
        list->setValues(mergedFaces(list->getValues(),
                                    static_cast<const PropertyMaterialList&>(own).getValues(),
                                    static_cast<const PropertyMaterialList&>(shown).getValues()));
    }
    else if (auto* one = dynamic_cast<PropertyMaterial*>(out.get())) {
        one->setValue(mergedFaces({one->getValue()},
                                  {static_cast<const PropertyMaterial&>(own).getValue()},
                                  {static_cast<const PropertyMaterial&>(shown).getValue()})
                          .front());
    }
    return out;
}

void SavedValues::set(const Property& prop, std::unique_ptr<Property> own)
{
    clear(prop);
    if (!prop.getContainer() || !prop.hasName() || same(prop, *own)) {
        return;
    }
    Store& s = store();
    std::lock_guard<std::mutex> lock(s.mutex);
    Entry& entry = s.entries[prop.getContainer()][prop.getName()];
    entry.own = std::move(own);
    entry.shown.reset(prop.Copy());
    s.used = true;
}

void SavedValues::clear(const Property& prop)
{
    Store& s = store();
    if (!s.used) {
        return;
    }
    const auto docs = GetApplication().getDocuments();
    const bool writing = std::any_of(docs.begin(), docs.end(), [](const Document* doc) {
        return doc->isSavingCopy();
    });
    std::lock_guard<std::mutex> lock(s.mutex);
    if (!writing) {
        s.written.clear();
    }
    auto container = s.entries.find(prop.getContainer());
    if (container != s.entries.end()) {
        auto entry = container->second.find(prop.getName());
        if (entry != container->second.end()) {
            s.keep(entry->second.value);
            container->second.erase(entry);
        }
        if (container->second.empty()) {
            s.entries.erase(container);
        }
    }
    s.used = !s.entries.empty() || !s.written.empty();
}

Property* SavedValues::of(const Property& prop)
{
    Store& s = store();
    if (!s.used) {
        return nullptr;
    }
    std::lock_guard<std::mutex> lock(s.mutex);
    auto container = s.entries.find(prop.getContainer());
    if (container == s.entries.end()) {
        return nullptr;
    }
    auto found = container->second.find(prop.getName());
    if (found == container->second.end()) {
        return nullptr;
    }
    Entry& entry = found->second;
    auto value = merged(prop, *entry.own, *entry.shown);
    if (same(prop, *value)) {
        return nullptr;
    }
    if (!entry.value || !same(*entry.value, *value)) {
        s.keep(entry.value);
        entry.value = std::move(value);
        entry.value->setContainer(prop.getContainer());  // the AutoSaver asks whose property it writes
    }
    return entry.value.get();
}

std::unique_ptr<Property> SavedValues::displayed(const Property& prop, const Property& value)
{
    Store& s = store();
    if (!s.used) {
        return nullptr;
    }
    std::lock_guard<std::mutex> lock(s.mutex);
    auto container = s.entries.find(prop.getContainer());
    if (container == s.entries.end()) {
        return nullptr;
    }
    auto found = container->second.find(prop.getName());
    if (found == container->second.end()) {
        return nullptr;
    }
    const Entry& entry = found->second;
    if (same(value, *entry.own)) {
        return std::unique_ptr<Property>(entry.shown->Copy());
    }
    const auto* list = dynamic_cast<const PropertyMaterialList*>(&value);
    if (!list || !dynamic_cast<const PropertyMaterialList*>(entry.own.get())) {
        return nullptr;
    }
    // The faces the user changed show his look, the others the display's
    std::vector<Material> out = list->getValues();
    std::vector<Material> own = static_cast<const PropertyMaterialList&>(*entry.own).getValues();
    const auto& shown = static_cast<const PropertyMaterialList&>(*entry.shown).getValues();
    for (auto* faces : {&out, &own}) {
        if (faces->size() == 1) {  // one look for the whole body
            faces->resize(shown.size(), Material(faces->front()));
        }
    }
    if (out.size() != shown.size() || out.size() != own.size()) {
        return nullptr;
    }
    bool left = false;
    for (std::size_t i = 0; i < out.size(); ++i) {
        if (sameMaterial(out[i], own[i])) {
            out[i] = shown[i];
            left = true;
        }
    }
    if (!left) {
        return nullptr;
    }
    std::unique_ptr<Property> result(value.Copy());
    static_cast<PropertyMaterialList&>(*result).setValues(out);
    return result;
}

void SavedValues::forget(const PropertyContainer* container)
{
    Store& s = store();
    if (!s.used) {
        return;
    }
    std::lock_guard<std::mutex> lock(s.mutex);
    auto it = s.entries.find(container);
    if (it != s.entries.end()) {
        for (auto& entry : it->second) {
            s.keep(entry.second.value);
        }
        s.entries.erase(it);
    }
    for (auto& value : s.written) {
        if (value->getContainer() == container) {
            value->setContainer(nullptr);
        }
    }
    s.used = !s.entries.empty() || !s.written.empty();
}
