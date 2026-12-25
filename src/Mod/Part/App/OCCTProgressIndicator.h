// SPDX-License-Identifier: LGPL-2.1-or-later
/***************************************************************************
 *   Copyright (c) 2025 James Stanley <james@incoherency.co.uk>            *
 *                                                                         *
 *   This file is part of FreeCAD.                                         *
 *                                                                         *
 *   FreeCAD is free software: you can redistribute it and/or modify it    *
 *   under the terms of the GNU Lesser General Public License as           *
 *   published by the Free Software Foundation, either version 2.1 of the  *
 *   License, or (at your option) any later version.                       *
 *                                                                         *
 *   FreeCAD is distributed in the hope that it will be useful, but        *
 *   WITHOUT ANY WARRANTY; without even the implied warranty of            *
 *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU      *
 *   Lesser General Public License for more details.                       *
 *                                                                         *
 *   You should have received a copy of the GNU Lesser General Public      *
 *   License along with FreeCAD. If not, see                               *
 *   <https://www.gnu.org/licenses/>.                                      *
 *                                                                         *
 **************************************************************************/

#ifndef PART_OCCTPROGRESSINDICATOR_H
#define PART_OCCTPROGRESSINDICATOR_H

#include <chrono>
#include <memory>

#include <App/Application.h>
#include <Base/ProgressIndicator.h>
#include <Mod/Part/PartGlobal.h>

#include <Message_ProgressIndicator.hxx>

namespace Part
{

class PartExport OCCTProgressIndicator: public Message_ProgressIndicator
{
    Base::ProgressIndicator& baseIndicator;

public:
    OCCTProgressIndicator(Base::ProgressIndicator& indicator)
        : baseIndicator(indicator)
    {}

    /// Called on every OCCT progress tick when set. FoamCAD's GUI uses it to keep
    /// view navigation alive during a long boolean (BUG-2166).
    static void (*tickHook)();

    /// BUG-4343: a deadline for the long offsets that take a progress range (Part::Offset, Part::Thickness), set
    /// from Python around one call (Part.setKernelDeadline); 0 = none. Past it UserBreak stops the kernel, which
    /// then reports "not done". A whole-body offset of the drone fuselage ran over 9 minutes.
    static double deadline;  // seconds on the steady clock

    static double steadyNow()
    {
        return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
    }

    static bool hasDeadline()
    {
        return deadline > 0.0;
    }

    static bool pastDeadline()
    {
        return deadline > 0.0 && steadyNow() > deadline;
    }

    Standard_Boolean UserBreak() override
    {
        if (tickHook) {
            tickHook();
        }
        if (pastDeadline()) {
            return Standard_True;
        }
        return baseIndicator.userBreak();
    }

    void Show(const Message_ProgressScope& scope, const Standard_Boolean isForce) override
    {
        if (tickHook) {
            tickHook();
        }
        float pos = -1;  // negative means indeterminate
        if (!scope.IsInfinite()) {
            pos = static_cast<float>(GetPosition());
        }
        using ShowFlags = Base::ProgressIndicator::ShowFlags;
        baseIndicator.show(pos, isForce ? ShowFlags::Force : ShowFlags::None);
    }

    static OCCTProgressIndicator getAppIndicator()
    {
        return {App::GetApplication().getProgressIndicator()};
    }
};

/// BUG-5121: the offset of an imported cone can run for good in a loop that never asks UserBreak. While one of these
/// stands in a worker process (Part.setKernelStop), the process ends itself once `seconds` are over; whoever started
/// it reads the exit code. 0, the default everywhere else, does nothing.
class PartExport KernelStop
{
public:
    static double seconds;
    static constexpr int exitCode = 86;

    KernelStop();
    ~KernelStop();
    KernelStop(const KernelStop&) = delete;
    KernelStop& operator=(const KernelStop&) = delete;

private:
    struct Watch;
    std::unique_ptr<Watch> watch;
};

#if OCC_VERSION_HEX < 0x070600
// Stubs out OCCT Message_ProgressRange for OCCT versions below 7.5
class Message_ProgressRange
{
public:
    bool UserBreak()
    {
        return false;
    }
    void Show([[maybe_unused]] float position, [[maybe_unused]] bool isForce)
    {}
};
#endif

}  // namespace Part

#endif  // PART_OCCTPROGRESSINDICATOR_H
