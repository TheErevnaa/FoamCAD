// SPDX-License-Identifier: LGPL-2.1-or-later

#include <gtest/gtest.h>
#include <gp_Ax1.hxx>
#include <BRepTools.hxx>
#include <TopLoc_Datum3D.hxx>
#include <cstdint>
#include <bit>
#include "PartTestHelpers.h"
#include <Mod/Part/App/TopoShape.h>
#include "src/App/InitApplication.h"
#include <BRep_Builder.hxx>
#include <BRepCheck_Analyzer.hxx>
#include <BRepGProp.hxx>
#include <BRepPrimAPI_MakeBox.hxx>
#include <BRepPrimAPI_MakeCylinder.hxx>
#include <GProp_GProps.hxx>
#include <TopExp.hxx>
#include <TopExp_Explorer.hxx>
#include <TopLoc_Location.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Shell.hxx>
#include <TopoDS_Solid.hxx>
#include <TopTools_IndexedMapOfShape.hxx>
#include <gp_Trsf.hxx>
#include <gp_Quaternion.hxx>
#include <BRep_Tool.hxx>
#include <BRep_TEdge.hxx>
#include <BRepBuilderAPI_MakeFace.hxx>
#include <Geom_CylindricalSurface.hxx>
#include <Geom2d_Curve.hxx>
#include <Precision.hxx>
#include <TopoDS_Compound.hxx>
#include <gp.hxx>
#include <gp_Ax3.hxx>
#include <gp_Pln.hxx>
#include <sstream>
#include <numbers>
#include <vector>


class TopoShapeTest: public ::testing::Test
{
protected:
    static void SetUpTestSuite()
    {
        tests::initApplication();
    }

    void SetUp() override
    {
        Base::Interpreter().runString("import Part");
        _docName = App::GetApplication().getUniqueDocumentName("test");
        App::GetApplication().newDocument(_docName.c_str(), "testUser");
        _hasher = Base::Reference<App::StringHasher>(new App::StringHasher);
        ASSERT_EQ(_hasher.getRefCount(), 1);
    }

    void TearDown() override
    {
        App::GetApplication().closeDocument(_docName.c_str());
    }


private:
    std::string _docName;
    Data::ElementIDRefs _sid;
    App::StringHasherRef _hasher;
};

// clang-format off
TEST_F(TopoShapeTest, TestElementTypeFace1)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex("Face1"),
              std::make_pair(std::string("Face"), 1UL));
}

TEST_F(TopoShapeTest, TestElementTypeEdge12)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex("Edge12"),
              std::make_pair(std::string("Edge"), 12UL));
}

TEST_F(TopoShapeTest, TestElementTypeVertex3)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex("Vertex3"),
              std::make_pair(std::string("Vertex"), 3UL));
}

TEST_F(TopoShapeTest, TestElementTypeFacer)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex("Facer"),
              std::make_pair(std::string(), 0UL));
}

TEST_F(TopoShapeTest, TestElementTypeVertex)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex("Vertex"),
              std::make_pair(std::string(), 0UL));
}

TEST_F(TopoShapeTest, TestElementTypeEmpty)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex(""),
              std::make_pair(std::string(), 0UL));
}

TEST_F(TopoShapeTest, TestElementTypeNull)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex(nullptr),
              std::make_pair(std::string(), 0UL));
}

TEST_F(TopoShapeTest, TestElementTypeWithHash)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex(";#7:1;:G0;XTR;:H11a6:8,F.Face3"),
              std::make_pair(std::string("Face"), 3UL));
}

TEST_F(TopoShapeTest, TestElementTypeWithSubelements)
{
    EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex("Part.Body.Pad.Face3"),
              std::make_pair(std::string(), 0UL));
}

TEST_F(TopoShapeTest, TestElementTypeNonMatching)
{
    for (std::array elements = {"Face0", "Face01", "XFace3", "Face3extra"};
         const auto& element : elements) {
        EXPECT_EQ(Part::TopoShape::getElementTypeAndIndex(element),
                  std::make_pair(std::string(), 0UL));
    }
}

TEST_F(TopoShapeTest, TestTypeFace1)
{
    EXPECT_EQ(Part::TopoShape::getTypeAndIndex("Face1"),
              std::make_pair(std::string("Face"), 1UL));
}

TEST_F(TopoShapeTest, TestTypeEdge12)
{
    EXPECT_EQ(Part::TopoShape::getTypeAndIndex("Edge12"),
              std::make_pair(std::string("Edge"), 12UL));
}

TEST_F(TopoShapeTest, TestTypeVertex3)
{
    EXPECT_EQ(Part::TopoShape::getTypeAndIndex("Vertex3"),
              std::make_pair(std::string("Vertex"), 3UL));
}

TEST_F(TopoShapeTest, TestTypeFacer)
{
    EXPECT_EQ(Part::TopoShape::getTypeAndIndex("Facer"),
              std::make_pair(std::string("Facer"), 0UL));
}

TEST_F(TopoShapeTest, TestTypeVertex)
{
    EXPECT_EQ(Part::TopoShape::getTypeAndIndex("Vertex"),
              std::make_pair(std::string("Vertex"), 0UL));
}

TEST_F(TopoShapeTest, TestTypeEmpty)
{
    EXPECT_EQ(Part::TopoShape::getTypeAndIndex(""),
              std::make_pair(std::string(), 0UL));
}

TEST_F(TopoShapeTest, TestTypeNull)
{
    EXPECT_EQ(Part::TopoShape::getTypeAndIndex(nullptr),
              std::make_pair(std::string(), 0UL));
}

TEST_F(TopoShapeTest, TestGetSubshape)
{
    // Arrange
    auto [cube1, cube2] = PartTestHelpers::CreateTwoTopoShapeCubes();
    // Act
    auto face = cube1.getSubShape("Face2");
    auto vertex = cube2.getSubShape(TopAbs_VERTEX,2);
    auto silentFail = cube1.getSubShape("NotThere", true);
    // Assert
    EXPECT_EQ(face.ShapeType(), TopAbs_FACE);
    EXPECT_EQ(vertex.ShapeType(), TopAbs_VERTEX);
    EXPECT_TRUE(silentFail.IsNull());
    EXPECT_THROW(cube1.getSubShape("Face7"), Base::IndexError);          // Out of range
    EXPECT_THROW(cube1.getSubShape("WOOHOO", false), Base::ValueError);  // Invalid
}

// FoamCAD BUG-2488: a solid whose faces carry location chains (as document feature chains leave them) comes back
// from removeLocations with every chain baked into the geometry, the same faces in the same order, the same volume,
// valid, and the source untouched.
namespace
{
TopoDS_Solid chainedSolid(const TopoDS_Shape& source);

TopoDS_Solid chainedBox()
{
    return chainedSolid(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape());
}

TopoDS_Solid chainedSolid(const TopoDS_Shape& source)
{
    gp_Trsf turn;
    turn.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(0, 0, 1)), 0.7);
    turn.SetTranslationPart(gp_Vec(45129.1, 10762.9, 0.0));
    const TopLoc_Location there(turn);
    const TopLoc_Location back(turn.Inverted());  // another datum: the chain stays two items long
    BRep_Builder builder;
    TopoDS_Shell shell;
    builder.MakeShell(shell);
    for (TopExp_Explorer xp(source, TopAbs_FACE); xp.More(); xp.Next()) {
        builder.Add(shell, xp.Current().Moved(there).Moved(back));
    }
    TopoDS_Solid solid;
    builder.MakeSolid(solid);
    builder.Add(solid, shell);
    return solid;
}

double volumeOf(const TopoDS_Shape& shape)
{
    GProp_GProps props;
    BRepGProp::VolumeProperties(shape, props);
    return props.Mass();
}
}  // namespace

TEST_F(TopoShapeTest, RemoveLocationsBakesSubShapeChains)
{
    for (bool refit : {true, false}) {
        // Arrange
        TopoDS_Solid source = chainedBox();
        TopTools_IndexedMapOfShape before;
        TopExp::MapShapes(source, TopAbs_FACE, before);
        ASSERT_EQ(before.Extent(), 6);
        ASSERT_FALSE(TopoDS::Face(before(1)).Location().IsIdentity());
        // Act
        TopoDS_Shape result = Part::TopoShape(source).removeLocations(refit);
        // Assert
        TopTools_IndexedMapOfShape after;
        TopExp::MapShapes(result, TopAbs_FACE, after);
        ASSERT_EQ(after.Extent(), before.Extent());
        for (int i = 1; i <= after.Extent(); ++i) {
            EXPECT_TRUE(after(i).Location().IsIdentity()) << "Face" << i;
            GProp_GProps a, b;
            BRepGProp::SurfaceProperties(before(i), a);
            BRepGProp::SurfaceProperties(after(i), b);
            EXPECT_NEAR(a.CentreOfMass().Distance(b.CentreOfMass()), 0.0, 1e-6) << "Face" << i;
        }
        EXPECT_NEAR(volumeOf(result), volumeOf(source), 1e-6 * volumeOf(source));
        EXPECT_TRUE(BRepCheck_Analyzer(result).IsValid());
        EXPECT_FALSE(TopoDS::Face(before(1)).Location().IsIdentity());  // the source keeps its form
    }
}

TEST_F(TopoShapeTest, RemoveLocationsLeavesAPlainShapeAlone)
{
    TopoDS_Shape box = BRepPrimAPI_MakeBox(1.0, 2.0, 3.0).Shape();
    TopoDS_Shape result = Part::TopoShape(box).removeLocations(true);
    TopTools_IndexedMapOfShape faces;
    TopExp::MapShapes(result, TopAbs_FACE, faces);
    EXPECT_EQ(faces.Extent(), 6);
    EXPECT_NEAR(volumeOf(result), 6.0, 1e-9);
    EXPECT_TRUE(BRepCheck_Analyzer(result).IsValid());
}

// FoamCAD BUG-2488: the shape's own location is a document object's Placement; removeLocations bakes only the
// chains below it, so the body comes back where it was with the same Location().
TEST_F(TopoShapeTest, RemoveLocationsKeepsTheTopLocation)
{
    for (bool refit : {true, false}) {
        // Arrange
        gp_Trsf place;
        place.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(1, 1, 0)), 0.6);
        place.SetTranslationPart(gp_Vec(40.0, -25.0, 12.0));
        const TopoDS_Shape source = chainedBox().Moved(TopLoc_Location(place));
        TopTools_IndexedMapOfShape before;
        TopExp::MapShapes(source, TopAbs_FACE, before);  // world frame: the explorer composes the top location
        // Act
        TopoDS_Shape result = Part::TopoShape(source).removeLocations(refit);
        // Assert
        EXPECT_TRUE(result.Location().IsEqual(source.Location()));
        for (int row = 1; row <= 3; ++row) {
            for (int col = 1; col <= 4; ++col) {
                EXPECT_DOUBLE_EQ(result.Location().Transformation().Value(row, col), place.Value(row, col));
            }
        }
        TopTools_IndexedMapOfShape relative;
        TopExp::MapShapes(result.Located(TopLoc_Location()), TopAbs_FACE, relative);
        TopTools_IndexedMapOfShape after;
        TopExp::MapShapes(result, TopAbs_FACE, after);
        ASSERT_EQ(after.Extent(), before.Extent());
        for (int i = 1; i <= after.Extent(); ++i) {
            EXPECT_TRUE(relative(i).Location().IsIdentity()) << "Face" << i;
            GProp_GProps a, b;
            BRepGProp::SurfaceProperties(before(i), a);
            BRepGProp::SurfaceProperties(after(i), b);
            EXPECT_NEAR(a.CentreOfMass().Distance(b.CentreOfMass()), 0.0, 1e-6) << "Face" << i;
        }
        EXPECT_NEAR(volumeOf(result), volumeOf(source), 1e-6 * volumeOf(source));
        EXPECT_TRUE(BRepCheck_Analyzer(result).IsValid());
    }
}

// FoamCAD BUG-2488 (2A r13): a seam keeps its pair of pcurves through the refit; projected again they came back
// swapped on build 3 and turned a cylinder inside out (area -1885, volume -3142, invalid).
TEST_F(TopoShapeTest, RemoveLocationsKeepsACylinderSeam)
{
    for (bool refit : {true, false}) {
        // Arrange
        const TopoDS_Solid source = chainedSolid(BRepPrimAPI_MakeCylinder(10.0, 30.0).Shape());
        ASSERT_GT(volumeOf(source), 0.0);
        // Act
        const TopoDS_Shape result = Part::TopoShape(source).removeLocations(refit);
        // Assert
        EXPECT_NEAR(volumeOf(result), volumeOf(source), 1e-6 * volumeOf(source)) << "refit " << refit;
        EXPECT_TRUE(BRepCheck_Analyzer(result).IsValid()) << "refit " << refit;
    }
}

// FoamCAD BUG-2515: the refit projects a pcurve into the surface's base period; a cylinder face whose wire lies
// across 2 pi (u in [3, 7], no seam, as Boolean results leave them) got its u = 7 line back at u = 0.72: a broken
// wire in UV, area -114 for 200, invalid (the airliner skin: eight such cylinders, volume 124098768.9 for
// 128314801.9). The refit moves such a pcurve by whole periods back onto the face's wire.
TEST_F(TopoShapeTest, RemoveLocationsRefitKeepsPCurvesInTheFacePeriod)
{
    // Arrange
    Handle(Geom_CylindricalSurface) cylinder = new Geom_CylindricalSurface(gp_Ax3(gp::XOY()), 5.0);
    const TopoDS_Face face = BRepBuilderAPI_MakeFace(cylinder, 3.0, 7.0, 0.0, 10.0, Precision::Confusion());
    gp_Trsf turn, move;
    turn.SetRotation(gp_Ax1(gp_Pnt(1, 2, 3), gp_Dir(1, 1, 0)), 0.7);
    move.SetTranslation(gp_Vec(10, -4, 2));
    BRep_Builder builder;
    TopoDS_Compound source;
    builder.MakeCompound(source);
    builder.Add(source, face.Moved(TopLoc_Location(turn)).Moved(TopLoc_Location(move)));
    // a plane: the bake leaves its edges with no stored pcurve, the refit's copy stores one, so the count of curve
    // representations tells the refit from the bake it falls back to when the refit is invalid
    builder.Add(source, BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(50, 0, 0), gp_Dir(0, 0, 1)), 0, 1, 0, 1).Face());
    const auto representations = [](const TopoDS_Shape& shape) {
        int count = 0;
        for (TopExp_Explorer xp(shape, TopAbs_EDGE); xp.More(); xp.Next()) {
            count += Handle(BRep_TEdge)::DownCast(xp.Current().TShape())->Curves().Size();
        }
        return count;
    };
    // Act
    const TopoDS_Shape refit = Part::TopoShape(source).removeLocations(true);
    const TopoDS_Shape baked = Part::TopoShape(source).removeLocations(false);
    // Assert
    EXPECT_GT(representations(refit), representations(baked)) << "the refit was dropped for the bake";
    EXPECT_TRUE(BRepCheck_Analyzer(refit).IsValid());
    TopExp_Explorer xp(refit, TopAbs_FACE);
    ASSERT_TRUE(xp.More());
    const TopoDS_Face& cylinderFace = TopoDS::Face(xp.Current());
    GProp_GProps props;
    BRepGProp::SurfaceProperties(cylinderFace, props);
    EXPECT_NEAR(props.Mass(), 4.0 * 5.0 * 10.0, 1e-9);
    for (TopExp_Explorer xpEdge(cylinderFace, TopAbs_EDGE); xpEdge.More(); xpEdge.Next()) {
        double first = 0.0, last = 0.0;
        const Handle(Geom2d_Curve) pcurve = BRep_Tool::CurveOnSurface(TopoDS::Edge(xpEdge.Current()), cylinderFace,
                                                                      first, last);
        ASSERT_FALSE(pcurve.IsNull());
        for (double u : {pcurve->Value(first).X(), pcurve->Value(last).X()}) {
            EXPECT_GE(u, 3.0 - 1e-9);
            EXPECT_LE(u, 7.0 + 1e-9);
        }
    }
}

// FoamCAD BUG-2488: a transformation that is exactly the identity adds no location (TopLoc_Location(gp_Trsf)
// would add a new datum that no later composition cancels); a real one still moves the shape.
TEST_F(TopoShapeTest, IdentityTransformAddsNoLocation)
{
    Part::TopoShape shape(BRepPrimAPI_MakeBox(1.0, 2.0, 3.0).Shape());
    shape.setTransform(Base::Matrix4D());
    EXPECT_TRUE(shape.getShape().Location().IsIdentity());
    shape.transformShape(Base::Matrix4D(), false, true);
    EXPECT_TRUE(shape.getShape().Location().IsIdentity());
    Base::Matrix4D move;
    move.move(Base::Vector3d(1.0, 2.0, 3.0));
    shape.transformShape(move, false, true);
    EXPECT_FALSE(shape.getShape().Location().IsIdentity());
    EXPECT_DOUBLE_EQ(shape.getShape().Location().Transformation().TranslationPart().Z(), 3.0);
    shape.transformShape(Base::Matrix4D(), false, true);  // the identity on a moved shape keeps its one item
    EXPECT_TRUE(shape.getShape().Location().NextLocation().IsIdentity());
    shape.setTransform(move);
    EXPECT_DOUBLE_EQ(shape.getShape().Location().Transformation().TranslationPart().Y(), 2.0);
    shape.setTransform(Base::Matrix4D());
    EXPECT_TRUE(shape.getShape().Location().IsIdentity());
}

// FoamCAD BUG-2373 (was BUG-2438's settle test): every location of a shape reads back bit for bit, form included,
// through the text and the binary writers, on the first reopen and every later one. OCCT's readers re-derive each
// matrix (gp_Trsf::SetValues), so this held only for the text the writer had settled, an ulp off the shape in memory.
namespace
{
std::vector<std::uint64_t> locationBits(const TopoDS_Shape& shape)
{
    std::vector<std::uint64_t> bits;
    auto add = [&bits](const TopLoc_Location& loc) {
        for (TopLoc_Location rest = loc; !rest.IsIdentity(); rest = rest.NextLocation()) {
            const gp_Trsf& t = rest.FirstDatum()->Transformation();
            bits.push_back(static_cast<std::uint64_t>(t.Form()));
            bits.push_back(static_cast<std::uint64_t>(rest.FirstPower()));
            bits.push_back(std::bit_cast<std::uint64_t>(t.ScaleFactor()));
            for (int row = 1; row <= 3; ++row) {
                for (int col = 1; col <= 3; ++col) {
                    bits.push_back(std::bit_cast<std::uint64_t>(t.HVectorialPart().Value(row, col)));
                }
                bits.push_back(std::bit_cast<std::uint64_t>(t.TranslationPart().Coord(row)));
            }
        }
        const gp_Trsf whole = loc.Transformation();
        for (int row = 1; row <= 3; ++row) {
            for (int col = 1; col <= 4; ++col) {
                bits.push_back(std::bit_cast<std::uint64_t>(whole.Value(row, col)));
            }
        }
        bits.push_back(~0ULL);
    };
    add(shape.Location());
    for (const TopAbs_ShapeEnum type : {TopAbs_SOLID, TopAbs_FACE, TopAbs_EDGE, TopAbs_VERTEX}) {
        for (TopExp_Explorer xp(shape, type); xp.More(); xp.Next()) {
            add(xp.Current().Location());
        }
    }
    for (TopExp_Explorer xp(shape, TopAbs_FACE); xp.More(); xp.Next()) {
        TopLoc_Location loc;
        BRep_Tool::Surface(TopoDS::Face(xp.Current()), loc);
        add(loc);
    }
    return bits;
}

std::vector<std::uint64_t> pointBits(const TopoDS_Shape& shape)
{
    std::vector<std::uint64_t> bits;
    for (TopExp_Explorer xp(shape, TopAbs_VERTEX); xp.More(); xp.Next()) {
        const gp_Pnt p = BRep_Tool::Pnt(TopoDS::Vertex(xp.Current()));
        for (double v : {p.X(), p.Y(), p.Z()}) {
            bits.push_back(std::bit_cast<std::uint64_t>(v));
        }
    }
    return bits;
}

// a box under a rotated, offset sub-shape location (fcstd_brep_precision_check's replica case), a second rotation
// on top (a chain of two datums, one of them twice: a composite location) and a placed compound
TopoDS_Shape placedChain()
{
    gp_Trsf turn;
    turn.SetRotation(gp_Quaternion(gp_Vec(1, 2, 3), 30.0 * std::numbers::pi / 180.0));
    turn.SetTranslationPart(gp_Vec(3.3333333333333335, -1e-20, 1234.5678901234567));
    gp_Trsf tilt;
    tilt.SetRotation(gp_Ax1(gp_Pnt(5694.288319240909, 0.1, -7.0), gp_Dir(0.3, -1, 0.2)), 0.7);
    gp_Trsf move;
    move.SetTranslation(gp_Vec(1e5 / 3.0, -2.0 / 7.0, 1e-9));
    const TopoDS_Shape box =
        BRepPrimAPI_MakeBox(gp_Pnt(5694.288319240909, 9712.142578124998, 0.30000000000000004), 100, 80, 60).Shape();
    TopoDS_Compound compound;
    BRep_Builder builder;
    builder.MakeCompound(compound);
    const TopLoc_Location once(turn);
    const TopLoc_Location other(tilt);
    builder.Add(compound, box.Moved(once));
    builder.Add(compound, box.Moved(once).Moved(other).Moved(once));
    return compound.Moved(TopLoc_Location(move));
}
}  // namespace

TEST_F(TopoShapeTest, ExportBrepLocationsRoundTripExactly)
{
    // Arrange
    const TopoDS_Shape source = placedChain();
    auto reopened = [](const TopoDS_Shape& shape) {
        std::stringstream text;
        text.setf(std::ios::fixed, std::ios::floatfield);  // as the document's ZipWriter
        text.precision(16);
        Part::TopoShape(shape).exportBrep(text);
        Part::TopoShape back;
        back.importBrep(text);
        return back.getShape();
    };
    // Act
    const TopoDS_Shape master = reopened(source);
    const TopoDS_Shape replica = reopened(master);
    // Assert: bit for bit against the shape in memory, forms and composite products included
    ASSERT_FALSE(master.IsNull());
    EXPECT_EQ(pointBits(source).size(), 288U);
    EXPECT_EQ(locationBits(master), locationBits(source));
    EXPECT_EQ(pointBits(master), pointBits(source));
    EXPECT_EQ(locationBits(replica), locationBits(source));
    EXPECT_EQ(pointBits(replica), pointBits(source));
    EXPECT_EQ(master.Location().Transformation().Form(), gp_Translation);
}

TEST_F(TopoShapeTest, ExportBinaryLocationsRoundTripExactly)
{
    // Arrange
    const TopoDS_Shape source = placedChain();
    auto reopened = [](const TopoDS_Shape& shape) {
        std::stringstream bytes(std::ios::in | std::ios::out | std::ios::binary);
        Part::TopoShape(shape).exportBinary(bytes);
        Part::TopoShape back;
        back.importBinary(bytes);
        return back.getShape();
    };
    // Act
    const TopoDS_Shape master = reopened(source);
    const TopoDS_Shape replica = reopened(master);
    // Assert
    ASSERT_FALSE(master.IsNull());
    EXPECT_EQ(locationBits(master), locationBits(source));
    EXPECT_EQ(pointBits(master), pointBits(source));
    EXPECT_EQ(locationBits(replica), locationBits(source));
}

// a BREP text without the trailer (BRepTools::Write, older builds) still reads, as OCCT reads it
TEST_F(TopoShapeTest, ImportBrepWithoutExactLocationsReadsAsBefore)
{
    // Arrange
    const TopoDS_Shape source = placedChain();
    std::stringstream text;
    BRepTools::Write(source, text);
    // Act
    Part::TopoShape back;
    back.importBrep(text);
    // Assert: the same shape, to OCCT's reader precision
    ASSERT_FALSE(back.getShape().IsNull());
    const std::vector<std::uint64_t> want = pointBits(source);
    const std::vector<std::uint64_t> got = pointBits(back.getShape());
    ASSERT_EQ(got.size(), want.size());
    for (std::size_t i = 0; i < got.size(); ++i) {
        EXPECT_NEAR(std::bit_cast<double>(got[i]), std::bit_cast<double>(want[i]), 1e-6) << i;
    }
}

// clang-format on
