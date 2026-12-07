// SPDX-License-Identifier: LGPL-2.1-or-later
/***************************************************************************
 *   Copyright (c) 2019 Werner Mayer <wmayer[at]users.sourceforge.net>     *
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
/** \file FCGlobal.h
 *  \brief Include export or import macros.
 */


#ifndef FC_GLOBAL_H
#define FC_GLOBAL_H


#if defined(WIN64) || defined(_WIN64) || defined(__WIN64__) || defined(__CYGWIN__)
#  define FOAMCAD_DECL_EXPORT __declspec(dllexport)
#  define FOAMCAD_DECL_IMPORT __declspec(dllimport)
#else
#  define FOAMCAD_DECL_EXPORT
#  define FOAMCAD_DECL_IMPORT
#endif

// FoamCADBase
#ifdef FoamCADBase_EXPORTS
#  define BaseExport  FOAMCAD_DECL_EXPORT
#else
#  define BaseExport  FOAMCAD_DECL_IMPORT
#endif

// FoamCADApp
#ifdef FoamCADApp_EXPORTS
#       define AppExport   FOAMCAD_DECL_EXPORT
#       define DataExport  FOAMCAD_DECL_EXPORT
#else
#       define AppExport   FOAMCAD_DECL_IMPORT
#       define DataExport  FOAMCAD_DECL_IMPORT
#endif

// FoamGui
#ifdef FoamCADGui_EXPORTS
#  define GuiExport   FOAMCAD_DECL_EXPORT
#else
#  define GuiExport   FOAMCAD_DECL_IMPORT
#endif

// Disable copy/move
#define FC_DISABLE_COPY(Class) \
    Class(const Class &) = delete;\
    Class &operator=(const Class &) = delete;

#define FC_DISABLE_MOVE(Class) \
    Class(Class &&) = delete; \
    Class &operator=(Class &&) = delete;

#define FC_DISABLE_COPY_MOVE(Class) \
    FC_DISABLE_COPY(Class) \
    FC_DISABLE_MOVE(Class)

// Default copy/move
#define FC_DEFAULT_COPY(Class) \
    Class(const Class &) = default;\
    Class &operator=(const Class &) = default;

#define FC_DEFAULT_MOVE(Class) \
    Class(Class &&) = default; \
    Class &operator=(Class &&) = default;

#define FC_DEFAULT_COPY_MOVE(Class) \
    FC_DEFAULT_COPY(Class) \
    FC_DEFAULT_MOVE(Class)

#include <QtCore.h>
#ifndef HAVE_Q_DISABLE_COPY_MOVE
#define Q_DISABLE_COPY_MOVE FC_DEFAULT_COPY_MOVE
#endif

#endif //FC_GLOBAL_H
