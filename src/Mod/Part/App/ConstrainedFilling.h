// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   FoamCAD (BUG-1064): binding for OCCT's GeomFill_ConstrainedFilling,    *
 *   a Coons-style patch over 3 or 4 boundary curves with a G0 or G1        *
 *   (tangent to a support face) condition on each boundary.                *
 ***************************************************************************/

#ifndef PART_CONSTRAINEDFILLING_H
#define PART_CONSTRAINEDFILLING_H

#include <vector>

#include <TopoDS_Edge.hxx>
#include <TopoDS_Face.hxx>

#include <Mod/Part/PartGlobal.h>

namespace Part
{

/// One boundary of a constrained filling: an edge, and the face it lies on when the patch
/// must leave it tangent to that face (a null face means G0, position only).
struct PartExport ConstrainedBoundary
{
    TopoDS_Edge edge;
    TopoDS_Face support;
};

/// Fill the closed loop of 3 or 4 consecutive boundaries (any order within the loop's
/// direction, any edge direction) with a single B-spline patch.
/// The boundaries are the patch's sides in the order given: the first and third face
/// each other, the second and fourth likewise, which is the U / V assignment of the
/// result. Throws Standard_Failure when the loop is open or the construction fails.
PartExport TopoDS_Face makeConstrainedFilling(
    const std::vector<ConstrainedBoundary>& boundaries,
    int maxDegree,
    int maxSegments,
    double tol3d,
    double tolAngle,
    bool noCheck
);

}  // namespace Part

#endif  // PART_CONSTRAINEDFILLING_H
