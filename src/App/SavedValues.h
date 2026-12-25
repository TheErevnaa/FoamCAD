// SPDX-License-Identifier: LGPL-2.1-or-later

/****************************************************************************
 *   This file is part of FoamCAD, a modified version of FreeCAD.           *
 *                                                                          *
 *   FoamCAD is free software: you can redistribute it and/or modify it     *
 *   under the terms of the GNU Lesser General Public License as            *
 *   published by the Free Software Foundation, either version 2.1 of the   *
 *   License, or (at your option) any later version.                        *
 ***************************************************************************/

#pragma once

#include <memory>
#include "FCGlobal.h"

namespace App
{
class Property;
class PropertyContainer;

/**
 * FoamCAD (F-20-3): the value a file gets while a property shows a temporary one.
 *
 * Colours by region, isolation or a form's preview write into the properties of the view providers, and every way of
 * writing a file (save, copy, sliced copy, the GUI part of a worker's save, the AutoSaver, copy and paste) wrote what
 * was on screen; the user's own colours were lost. Taking the display off around a write is no cure: the AutoSaver
 * sends no signal, and a sliced copy runs over many turns of the event loop. So the display hands the user's value
 * over here, and PropertyContainer::Save writes that one. What the user changes meanwhile is the user's: a file gets
 * it, for a list of materials per face and per term (one face coloured while the display colours the others).
 *
 * To be called on the GUI thread, in the same turn as the change of the property: that change is what makes a running
 * sliced copy start again.
 */
namespace SavedValues
{
/// *prop* now holds a temporary value; *own* (same type) is the user's. Nothing is kept if both are equal.
AppExport void set(const Property& prop, std::unique_ptr<Property> own);
/// The display of *prop* is over.
AppExport void clear(const Property& prop);
/// The user's value of a property that holds *live*, was given *shown* by the display and had *own* before.
AppExport std::unique_ptr<Property> merged(const Property& live, const Property& own, const Property& shown);
/// The value to write for *prop*; null: its own. It lives until every write that started with it has ended.
Property* of(const Property& prop);
/// What undo or redo has to put into *prop* to give the user *value* back while a display is on; null: *value* itself.
/// A transaction keeps the user's values (`of`), else undo after the end of the display would bring its colours back.
std::unique_ptr<Property> displayed(const Property& prop, const Property& value);
/// *container* is being destroyed.
void forget(const PropertyContainer* container);
}  // namespace SavedValues

}  // namespace App
