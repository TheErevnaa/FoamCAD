// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   FoamCAD (BUG-1064): binding for OCCT's GeomFill_ConstrainedFilling.    *
 ***************************************************************************/

#include <algorithm>
#include <utility>
#include <vector>

#include <Adaptor2d_Curve2d.hxx>
#include <Adaptor3d_CurveOnSurface.hxx>
#include <BRep_Tool.hxx>
#include <BRepAdaptor_Curve.hxx>
#include <BRepBuilderAPI_MakeFace.hxx>
#include <Geom2d_Curve.hxx>
#include <Geom_BezierCurve.hxx>
#include <GeomAdaptor_Curve.hxx>
#include <GeomAbs_CurveType.hxx>
#include <gp_Vec.hxx>
#include <TopoDS_Edge.hxx>
#include <TColgp_Array1OfPnt.hxx>
#include <Geom2dAdaptor_Curve.hxx>
#include <Geom_BSplineSurface.hxx>
#include <GeomAdaptor_Surface.hxx>
#include <GeomFill_BoundWithSurf.hxx>
#include <GeomFill_Boundary.hxx>
#include <GeomFill_ConstrainedFilling.hxx>
#include <GeomFill_SimpleBound.hxx>
#include <gp_Pnt.hxx>
#include <Precision.hxx>
#include <Standard_ConstructionError.hxx>
#include <Standard_Failure.hxx>

#include "ConstrainedFilling.h"


namespace Part
{

namespace
{

// A support normal held right up to the corner is only possible when the adjacent boundary
// leaves tangent to the support. Otherwise OCCT (which only reconciles corners where both
// sides are constrained) lets the tangency correction pull the neighbouring boundaries off
// their curves. Near each end this bound therefore blends the support normal into the normal
// the two boundaries meeting there dictate, so the patch still interpolates every boundary and
// is tangent to the support away from the corners.
class CornerBound: public GeomFill_BoundWithSurf
{
public:
    CornerBound(const Adaptor3d_CurveOnSurface& curve, double tol3d, double tolAngle)
        : GeomFill_BoundWithSurf(curve, tol3d, tolAngle)
    {}

    void setCorner(int end, const gp_Pnt& at, const gp_Vec& normal, double reach)
    {
        corner[end] = at;
        cornerNormal[end] = normal;
        span[end] = reach;
        active[end] = true;
    }

    gp_Vec Norm(const double U) const override
    {
        const gp_Vec base = GeomFill_BoundWithSurf::Norm(U);
        const double magnitude = base.Magnitude();
        if (magnitude < Precision::Confusion()) {
            return base;
        }
        gp_Pnt p;
        gp_Vec tangent;
        D1(U, p, tangent);
        gp_Vec blended = base.Normalized();
        for (int end = 0; end < 2; ++end) {
            if (!active[end] || span[end] <= Precision::Confusion()) {
                continue;
            }
            const double t = std::min(p.Distance(corner[end]) / span[end], 1.0);
            const double w = 1.0 - t * t * (3.0 - 2.0 * t);  // 1 at the corner, 0 beyond `span`
            if (w <= 0.0) {
                continue;
            }
            gp_Vec n = cornerNormal[end];
            if (n.Dot(blended) < 0.0) {
                n.Reverse();
            }
            blended = blended * (1.0 - w) + n * w;
            if (blended.Magnitude() > Precision::Confusion()) {
                blended.Normalize();
            }
        }
        return blended * magnitude;
    }

private:
    gp_Pnt corner[2];
    gp_Vec cornerNormal[2];
    double span[2] = {0.0, 0.0};
    bool active[2] = {false, false};
};

class CornerBound;

struct Side
{
    Handle(GeomFill_Boundary) bound;
    TopoDS_Edge edge;
    CornerBound* cornered = nullptr;  // owned by `bound`
    gp_Pnt first;
    gp_Pnt last;
};

void reverseBound(const Handle(GeomFill_Boundary)& bound)
{
    double first = 0.0;
    double last = 0.0;
    bound->Bounds(first, last);
    bound->Reparametrize(first, last, false, false, 0.0, 0.0, true);
}

// OCCT sizes the blending functions of one direction from the degree its two opposite
// boundaries are approximated with. A straight boundary is approximated with degree 1, which
// cannot carry the cubic tangency blend of a constrained side across from it, so the
// constraint is silently dropped (the patch stays G0). The same line as a cubic Bezier with
// off-centre inner poles is still geometrically straight but needs degree 3.
Handle(Adaptor3d_Curve) cubicLine(const gp_Pnt& a, const gp_Pnt& b)
{
    const gp_Vec d(a, b);
    TColgp_Array1OfPnt poles(1, 4);
    poles(1) = a;
    poles(2) = a.Translated(d * 0.25);
    poles(3) = a.Translated(d * 0.75);
    poles(4) = b;
    Handle(Geom_BezierCurve) bezier = new Geom_BezierCurve(poles);
    return new GeomAdaptor_Curve(bezier);
}

Side makeSide(const ConstrainedBoundary& item, double tol3d, double tolAngle)
{
    if (item.edge.IsNull()) {
        throw Standard_ConstructionError("constrained filling: a boundary edge is null");
    }
    BRepAdaptor_Curve curve(item.edge);
    Side side;
    side.edge = item.edge;
    side.first = curve.Value(curve.FirstParameter());
    side.last = curve.Value(curve.LastParameter());

    if (item.support.IsNull()) {
        Handle(Adaptor3d_Curve) c3d = new BRepAdaptor_Curve(item.edge);
        if (curve.GetType() == GeomAbs_Line) {
            c3d = cubicLine(side.first, side.last);
        }
        side.bound = new GeomFill_SimpleBound(c3d, tol3d, tolAngle);
        return side;
    }

    // G1: the edge as a curve on the support face, so the surface normal is known along it.
    double f = 0.0;
    double l = 0.0;
    Handle(Geom2d_Curve) pcurve = BRep_Tool::CurveOnSurface(item.edge, item.support, f, l);
    Handle(Geom_Surface) surface = BRep_Tool::Surface(item.support);
    if (pcurve.IsNull() || surface.IsNull()) {
        throw Standard_ConstructionError(
            "constrained filling: the support face does not own the boundary edge"
        );
    }
    Handle(Adaptor2d_Curve2d) c2d = new Geom2dAdaptor_Curve(pcurve, f, l);
    Handle(Adaptor3d_Surface) s3d = new GeomAdaptor_Surface(surface);
    Adaptor3d_CurveOnSurface onSurface(c2d, s3d);
    Handle(GeomFill_BoundWithSurf) bound = new CornerBound(onSurface, tol3d, tolAngle);
    side.cornered = static_cast<CornerBound*>(bound.get());
    side.bound = bound;
    return side;
}

}  // namespace

TopoDS_Face makeConstrainedFilling(
    const std::vector<ConstrainedBoundary>& boundaries,
    int maxDegree,
    int maxSegments,
    double tol3d,
    double tolAngle,
    bool noCheck
)
{
    const size_t count = boundaries.size();
    if (count != 3 && count != 4) {
        throw Standard_ConstructionError("constrained filling takes 3 or 4 boundaries");
    }
    if (maxDegree < 2 || maxSegments < 1) {
        throw Standard_ConstructionError("constrained filling: MaxDeg must be >= 2 and MaxSeg >= 1");
    }

    std::vector<Side> sides;
    sides.reserve(count);
    for (const auto& item : boundaries) {
        sides.push_back(makeSide(item, tol3d, tolAngle));
    }

    // Direct every side so that each one ends where the next one starts. The first side is
    // directed toward the second; the rest follow the previous side's end.
    const double join = std::max(tol3d, Precision::Confusion());
    auto nearer = [](const gp_Pnt& p, const Side& s) {
        return std::min(p.Distance(s.first), p.Distance(s.last));
    };
    {
        Side& a = sides[0];
        const Side& b = sides[1];
        if (nearer(a.first, b) < nearer(a.last, b)) {
            reverseBound(a.bound);
            std::swap(a.first, a.last);
        }
    }
    for (size_t i = 1; i < count; ++i) {
        Side& prev = sides[i - 1];
        Side& cur = sides[i];
        if (prev.last.Distance(cur.first) > join) {
            if (prev.last.Distance(cur.last) <= join) {
                reverseBound(cur.bound);
                std::swap(cur.first, cur.last);
            }
            else {
                throw Standard_ConstructionError(
                    "constrained filling: boundary edges do not connect end to start"
                );
            }
        }
    }
    if (sides[count - 1].last.Distance(sides[0].first) > join) {
        throw Standard_ConstructionError("constrained filling: the boundary loop is not closed");
    }

    // Corner normals for the constrained sides: the normal the side and its neighbour dictate.
    auto leaving = [](const Side& side, const gp_Pnt& at) {
        BRepAdaptor_Curve curve(side.edge);
        gp_Pnt p;
        gp_Vec v;
        if (curve.Value(curve.FirstParameter()).Distance(at)
            <= curve.Value(curve.LastParameter()).Distance(at)) {
            curve.D1(curve.FirstParameter(), p, v);
        }
        else {
            curve.D1(curve.LastParameter(), p, v);
            v.Reverse();
        }
        return v;
    };
    for (size_t i = 0; i < count; ++i) {
        CornerBound* bound = sides[i].cornered;
        if (!bound) {
            continue;
        }
        const Side& before = sides[(i + count - 1) % count];
        const Side& after = sides[(i + 1) % count];
        const double reach = 0.2 * sides[i].first.Distance(sides[i].last);
        const gp_Vec atStart = leaving(sides[i], sides[i].first).Crossed(leaving(before, sides[i].first));
        const gp_Vec atEnd = leaving(sides[i], sides[i].last).Crossed(leaving(after, sides[i].last));
        if (atStart.Magnitude() > Precision::Confusion()) {
            bound->setCorner(0, sides[i].first, atStart.Normalized(), reach);
        }
        if (atEnd.Magnitude() > Precision::Confusion()) {
            bound->setCorner(1, sides[i].last, atEnd.Normalized(), reach);
        }
    }

    GeomFill_ConstrainedFilling filling(maxDegree, maxSegments);
    if (count == 4) {
        filling.Init(sides[0].bound, sides[1].bound, sides[2].bound, sides[3].bound, noCheck);
    }
    else {
        filling.Init(sides[0].bound, sides[1].bound, sides[2].bound, noCheck);
    }

    Handle(Geom_BSplineSurface) surface = filling.Surface();
    if (surface.IsNull()) {
        throw Standard_ConstructionError("constrained filling produced no surface");
    }
    BRepBuilderAPI_MakeFace face(surface, Precision::Confusion());
    if (!face.IsDone()) {
        throw Standard_ConstructionError("constrained filling: the surface could not be made a face");
    }
    return face.Face();
}

}  // namespace Part
