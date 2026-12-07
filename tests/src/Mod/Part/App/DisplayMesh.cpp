// SPDX-License-Identifier: LGPL-2.1-or-later

// BUG-2624: Part::estimateDisplayMeshNodes, the estimate ViewProviderPartExt uses to build a few-face but large
// display mesh (a 60 m enclosure sphere under the 2 mm cap) off the GUI thread.

#include <gtest/gtest.h>

#include <BRepPrimAPI_MakeBox.hxx>
#include <BRepPrimAPI_MakeCylinder.hxx>
#include <BRepPrimAPI_MakeSphere.hxx>
#include <BRepBuilderAPI_MakeFace.hxx>
#include <GeomAPI_PointsToBSplineSurface.hxx>
#include <Geom_BSplineSurface.hxx>
#include <TColgp_Array2OfPnt.hxx>
#include <cmath>

#include "Mod/Part/App/DisplayMesh.h"

// NOLINTBEGIN
namespace
{
Part::DisplayMeshParams foamcadDefaults(double capMm = 2.0)
{
    Part::DisplayMeshParams params;  // object Deviation 0.2 %, AngularDeflection 28.65 deg, FoamCAD caps
    params.deviation = 0.2;
    params.angularDeg = 28.65;
    params.maxDeflection = capMm;
    params.maxAngularDeg = 5.0;
    return params;
}
constexpr double kBackgroundMeshNodes = 1000.0;  // the Mod/Part/BackgroundMeshNodes default
}  // namespace

TEST(DisplayMeshEstimate, planarFacesCountNothing)
{
    EXPECT_EQ(Part::estimateDisplayMeshNodes(BRepPrimAPI_MakeBox(1.0e5, 6.0e4, 4.0e3).Shape(), foamcadDefaults()),
              0.0);
}

TEST(DisplayMeshEstimate, emptyShapeCountsNothing)
{
    EXPECT_EQ(Part::estimateDisplayMeshNodes(TopoDS_Shape(), foamcadDefaults()), 0.0);
}

TEST(DisplayMeshEstimate, pavilionEnclosureSphereGoesToTheBackground)
{
    // the circumscribing sphere of the pavilion fixture (106 x 57 x 4.4 m): ~250k nodes, 10 s of BRepMesh
    const auto sphere = BRepPrimAPI_MakeSphere(60247.0).Shape();
    EXPECT_GE(Part::estimateDisplayMeshNodes(sphere, foamcadDefaults()), kBackgroundMeshNodes);
    // without the absolute cap the relative deflection governs and the mesh is small again
    EXPECT_LT(Part::estimateDisplayMeshNodes(sphere, foamcadDefaults(0.0)), kBackgroundMeshNodes);
}

TEST(DisplayMeshEstimate, smallCurvedShapesStayOnTheGuiThread)
{
    EXPECT_LT(Part::estimateDisplayMeshNodes(BRepPrimAPI_MakeSphere(10.0).Shape(), foamcadDefaults()),
              kBackgroundMeshNodes);
    EXPECT_LT(Part::estimateDisplayMeshNodes(BRepPrimAPI_MakeCylinder(5.0, 40.0).Shape(), foamcadDefaults()),
              kBackgroundMeshNodes);
    EXPECT_LT(Part::estimateDisplayMeshNodes(BRepPrimAPI_MakeSphere(500.0).Shape(), foamcadDefaults()),
              kBackgroundMeshNodes);
}

// BUG-4410: a freeform face counted as 0 nodes, so a 4-face blade (drone Blade1, 62k nodes, 1.7 s of BRepMesh) was
// meshed on the GUI thread inside one open slice. A thin cambered blade skin, 130 mm span, interpolated through
// 24 x 8 points like a loft: the mesh it really gets and its estimate are both above the background threshold.
TEST(DisplayMeshEstimate, bsplineBladeSkinGoesToTheBackground)
{
    constexpr int nChord = 24;
    constexpr int nSpan = 8;
    TColgp_Array2OfPnt points(1, nChord, 1, nSpan);
    for (int i = 1; i <= nChord; ++i) {
        const double t = 2.0 * M_PI * (i - 1) / (nChord - 1);  // round the section, trailing edge to trailing edge
        for (int j = 1; j <= nSpan; ++j) {
            const double z = 130.0 * (j - 1) / (nSpan - 1);
            const double chord = 22.0 - 0.1 * z;
            const double x = 0.5 * chord * (1.0 + std::cos(t));
            const double y = 0.06 * chord * std::sin(t) * (1.0 + 0.3 * std::cos(t)) + 0.02 * z;
            points(i, j) = gp_Pnt(x, y, z);
        }
    }
    const Handle(Geom_BSplineSurface) surface = GeomAPI_PointsToBSplineSurface(points).Surface();
    ASSERT_FALSE(surface.IsNull());
    const TopoDS_Shape face = BRepBuilderAPI_MakeFace(surface, 1e-6).Shape();
    const auto mesh = Part::buildDisplayMesh(face, foamcadDefaults());
    ASSERT_TRUE(mesh);
    EXPECT_GE(mesh->coords.size() / 3.0, kBackgroundMeshNodes);
    EXPECT_GE(Part::estimateDisplayMeshNodes(face, foamcadDefaults()), kBackgroundMeshNodes);
}

// BUG-4124: Coin's SoIndexedLineSet reads two indices per polyline. A seam slot of one point (BUG-4102) made it take
// the -1 as a point (coords[-1], an access violation in a pick) and run into the next edge. The seam slot is its
// first point twice: zero length, so it draws nothing, and every edge keeps its slot.
TEST(DisplayMeshLines, everySlotHasTwoIndicesAndTheSeamIsZeroLength)
{
    const auto mesh = Part::buildDisplayMesh(BRepPrimAPI_MakeCylinder(5.0, 40.0).Shape(), foamcadDefaults());
    ASSERT_TRUE(mesh);
    std::vector<std::vector<int32_t>> slots(1);
    for (int32_t value : mesh->lineIndex) {
        if (value < 0) {
            slots.emplace_back();
        }
        else {
            slots.back().push_back(value);
        }
    }
    slots.pop_back();  // after the last -1
    ASSERT_EQ(slots.size(), 3u);  // two circles and the seam, in Edge order
    int zeroLength = 0;
    for (const auto& slot : slots) {
        EXPECT_GE(slot.size(), 2u);
        if (slot.size() == 2 && slot[0] == slot[1]) {
            ++zeroLength;
        }
    }
    EXPECT_EQ(zeroLength, 1);
}
// NOLINTEND
