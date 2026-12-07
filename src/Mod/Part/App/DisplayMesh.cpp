// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2026 FoamCAD contributors                               *
 *                                                                         *
 *   This file is part of the FoamCAD CAx development system.              *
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
 *   You should have received a copy of the GNU Library General Public    *
 *   License along with this library; see the file COPYING.LIB. If not,    *
 *   write to the Free Software Foundation, Inc., 59 Temple Place,         *
 *   Suite 330, Boston, MA  02111-1307, USA                                *
 *                                                                         *
 ***************************************************************************/

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <list>
#include <map>
#include <mutex>
#include <set>
#include <unordered_map>

#include <Bnd_Box.hxx>
#include <BRep_Tool.hxx>
#include <BRepAdaptor_Surface.hxx>
#include <BRepBndLib.hxx>
#include <BRepBuilderAPI_Copy.hxx>
#include <BRepGProp.hxx>
#include <BRepMesh_IncrementalMesh.hxx>
#include <BRepTools.hxx>
#include <gp.hxx>
#include <gp_Cylinder.hxx>
#include <gp_Pnt.hxx>
#include <gp_Sphere.hxx>
#include <gp_Trsf.hxx>
#include <gp_Vec.hxx>
#include <GProp_GProps.hxx>
#include <IMeshTools_Parameters.hxx>
#include <Message_ProgressIndicator.hxx>
#include <Poly_Polygon3D.hxx>
#include <Poly_PolygonOnTriangulation.hxx>
#include <Poly_Triangulation.hxx>
#include <Precision.hxx>
#include <Standard_Version.hxx>
#include <TColgp_Array1OfDir.hxx>
#include <TColgp_Array1OfPnt.hxx>
#include <TColStd_Array1OfInteger.hxx>
#include <TopAbs_Orientation.hxx>
#include <TopExp.hxx>
#include <TopExp_Explorer.hxx>
#include <TopLoc_Location.hxx>
#include <TopoDS.hxx>
#include <TopoDS_Edge.hxx>
#include <TopoDS_Face.hxx>
#include <TopoDS_Vertex.hxx>
#include <TopTools_IndexedDataMapOfShapeListOfShape.hxx>
#include <TopTools_IndexedMapOfShape.hxx>

#include <App/Application.h>
#include <Base/Exception.h>
#include <Base/Parameter.h>
#include <Base/Tools.h>

#include "DisplayMesh.h"
#include "ShapeMapHasher.h"
#include "Tools.h"


using namespace Part;

namespace
{
using Clock = std::chrono::steady_clock;

double msSince(Clock::time_point since)
{
    return std::chrono::duration<double, std::milli>(Clock::now() - since).count();
}

// BUG-4410: BRepMesh's deflection control refines a freeform face (B-spline, Bezier, revolved or extruded
// curve, offset) by inserting nodes wherever a triangle leaves the surface by more than the deflection d, so its
// node count follows its area, not a radius: on the w3-M2c drone such faces came out at one node per 0.4-5.5 d
// of spacing (Blade1 6955 mm2 at d 0.31: 62k nodes, 1.7 s; a revolved tail-boom nose at d 2: 15k nodes). They
// count as area / d^2. The area is a 8 x 8 midpoint sum of |Su x Sv| over the face's UV box: some 64 surface
// evaluations, so the estimate stays cheap on the GUI thread (BRepGProp took up to 30 ms on these faces).
constexpr int kAreaSamples = 8;

double sampledFaceArea(const TopoDS_Face& face, const BRepAdaptor_Surface& surface, double fallback)
{
    double u0, u1, v0, v1;
    BRepTools::UVBounds(face, u0, u1, v0, v1);
    if (Precision::IsInfinite(u0) || Precision::IsInfinite(u1) || Precision::IsInfinite(v0)
        || Precision::IsInfinite(v1) || u1 <= u0 || v1 <= v0) {
        return fallback;
    }
    const double du = (u1 - u0) / kAreaSamples;
    const double dv = (v1 - v0) / kAreaSamples;
    double area = 0.0;
    gp_Pnt point;
    gp_Vec alongU, alongV;
    for (int i = 0; i < kAreaSamples; ++i) {
        for (int j = 0; j < kAreaSamples; ++j) {
            surface.D1(u0 + (i + 0.5) * du, v0 + (j + 0.5) * dv, point, alongU, alongV);
            area += alongU.Crossed(alongV).Magnitude();
        }
    }
    return area * du * dv;
}

// D51 (BUG-3547): the display deflection comes from the bounding box, so a thin solid (a 0.8-3 mm propeller blade
// in a 150 mm box) is meshed with chords near its own thickness and its two sides cross: the blade speckles.
// Each solid's deflection is capped at kThicknessShare of its mean thickness, about 2 V / A (a plate of thickness
// t: V = A t / 2 counting both sides). Measured only for a solid whose smallest box side is under
// kThinBoxFactor deflections, so a large body pays no mass-property integration.
constexpr double kThicknessShare = 0.1;
constexpr double kThinBoxFactor = 100.0;

double thicknessCappedDeflection(const TopoDS_Shape& shape, double deflection)
{
    for (TopExp_Explorer it(shape, TopAbs_SOLID); it.More(); it.Next()) {
        const TopoDS_Shape& solid = it.Current();
        Bnd_Box box;
        BRepBndLib::Add(solid, box, Standard_False);
        if (box.IsVoid()) {
            continue;
        }
        double xMin, yMin, zMin, xMax, yMax, zMax;
        box.Get(xMin, yMin, zMin, xMax, yMax, zMax);
        if (std::min({xMax - xMin, yMax - yMin, zMax - zMin}) >= kThinBoxFactor * deflection) {
            continue;
        }
        GProp_GProps volume, area;
        BRepGProp::VolumeProperties(solid, volume);
        BRepGProp::SurfaceProperties(solid, area);
        if (area.Mass() <= 0.0) {
            continue;
        }
        const double thickness = 2.0 * std::abs(volume.Mass()) / area.Mass();
        if (thickness > 0.0) {
            deflection = std::min(deflection, kThicknessShare * thickness);
        }
    }
    return std::max(deflection, Precision::Confusion());
}

// Blob layout (little endian): 72 byte header, then the five arrays back to back.
//   0 char[4] "FDMB" | 4 u32 version | 8 i32 vertexStart | 12 u32 flags (0)
//  16 f64 deflection | 24 f64 angularDeg
//  32 u64 nCoords | 40 u64 nNormals | 48 u64 nFaceIndex | 56 u64 nPartIndex | 64 u64 nLineIndex  (element counts)
//  72 coords f32[] | normals f32[] | faceIndex i32[] | partIndex i32[] | lineIndex i32[]
// Test/test_display_mesh_blob.py reads these three constants from this file; keep their spelling.
constexpr size_t kBlobHeaderBytes = 72;
constexpr uint32_t kBlobVersion = 1;
constexpr char kBlobMagic[5] = "FDMB";

template<class T>
void put(std::string& out, size_t at, T value)
{
    std::memcpy(&out[at], &value, sizeof(T));
}

template<class T>
T get(const char* data, size_t at)
{
    T value;
    std::memcpy(&value, data + at, sizeof(T));
    return value;
}

template<class T>
void append(std::string& out, size_t& at, const std::vector<T>& v)
{
    if (!v.empty()) {
        std::memcpy(&out[at], v.data(), v.size() * sizeof(T));
    }
    at += v.size() * sizeof(T);
}

template<class T>
void take(const char* data, size_t& at, std::vector<T>& v, uint64_t count)
{
    v.resize(static_cast<size_t>(count));
    if (count) {
        std::memcpy(v.data(), data + at, static_cast<size_t>(count) * sizeof(T));
    }
    at += static_cast<size_t>(count) * sizeof(T);
}

// Lets BRepMesh_IncrementalMesh stop early when `flag` turns true. UserBreak() may run on OCCT pool threads.
class CancelIndicator: public Message_ProgressIndicator
{
public:
    explicit CancelIndicator(const std::atomic<bool>* flag)
        : flag(flag)
    {}
    bool UserBreak() override
    {
        return flag->load(std::memory_order_relaxed);
    }
    void Show(const Message_ProgressScope&, const bool) override
    {}

private:
    const std::atomic<bool>* flag;
};
}  // namespace

DisplayMeshParams DisplayMeshParams::fromPreferences()
{
    ParameterGrp::handle hGrp = App::GetApplication().GetParameterGroupByPath(
        "User parameter:BaseApp/Preferences/Mod/Part"
    );
    DisplayMeshParams p;
    // same defaults as ViewProviderPartExt::loadParameter
    p.deviation = static_cast<float>(hGrp->GetFloat("MeshDeviation", 0.2));
    p.angularDeg = static_cast<float>(hGrp->GetFloat("MeshAngularDeflection", 28.65));
    p.normalsFromUV = hGrp->GetBool("NormalsFromUVNodes", true);
    p.maxDeflection = hGrp->GetFloat("MeshDeviationMaxAbsolute", 0.0);
    p.maxAngularDeg = hGrp->GetFloat("MeshAngularDeflectionMax", 0.0);
    return p;
}

size_t DisplayMesh::bytes() const
{
    return coords.size() * sizeof(float) + normals.size() * sizeof(float)
        + (faceIndex.size() + partIndex.size() + lineIndex.size()) * sizeof(int32_t);
}

std::string DisplayMesh::toBlob() const
{
    std::string out(kBlobHeaderBytes + bytes(), '\0');
    std::memcpy(&out[0], kBlobMagic, 4);
    put<uint32_t>(out, 4, kBlobVersion);
    put<int32_t>(out, 8, vertexStart);
    put<uint32_t>(out, 12, 0);
    put<double>(out, 16, deflection);
    put<double>(out, 24, angularDeg);
    put<uint64_t>(out, 32, coords.size());
    put<uint64_t>(out, 40, normals.size());
    put<uint64_t>(out, 48, faceIndex.size());
    put<uint64_t>(out, 56, partIndex.size());
    put<uint64_t>(out, 64, lineIndex.size());
    size_t at = kBlobHeaderBytes;
    append(out, at, coords);
    append(out, at, normals);
    append(out, at, faceIndex);
    append(out, at, partIndex);
    append(out, at, lineIndex);
    return out;
}

std::shared_ptr<DisplayMesh> DisplayMesh::fromBlob(const char* data, size_t size)
{
    if (size < kBlobHeaderBytes || std::memcmp(data, kBlobMagic, 4) != 0) {
        throw Base::ValueError("not a display mesh blob");
    }
    if (get<uint32_t>(data, 4) != kBlobVersion) {
        throw Base::ValueError("unsupported display mesh blob version");
    }
    const uint64_t nCoords = get<uint64_t>(data, 32);
    const uint64_t nNormals = get<uint64_t>(data, 40);
    const uint64_t nFace = get<uint64_t>(data, 48);
    const uint64_t nPart = get<uint64_t>(data, 56);
    const uint64_t nLine = get<uint64_t>(data, 64);
    // a corrupt count must not overflow the size check
    const uint64_t limit = static_cast<uint64_t>(size) / 4;
    if (nCoords > limit || nNormals > limit || nFace > limit || nPart > limit || nLine > limit
        || (nCoords + nNormals + nFace + nPart + nLine) * 4 + kBlobHeaderBytes != size
        || nCoords % 3 != 0 || nNormals % 3 != 0 || nFace % 4 != 0) {
        throw Base::ValueError("display mesh blob has inconsistent sizes");
    }
    auto mesh = std::make_shared<DisplayMesh>();
    mesh->vertexStart = get<int32_t>(data, 8);
    mesh->deflection = get<double>(data, 16);
    mesh->angularDeg = get<double>(data, 24);
    size_t at = kBlobHeaderBytes;
    take(data, at, mesh->coords, nCoords);
    take(data, at, mesh->normals, nNormals);
    take(data, at, mesh->faceIndex, nFace);
    take(data, at, mesh->partIndex, nPart);
    take(data, at, mesh->lineIndex, nLine);
    return mesh;
}

double Part::estimateDisplayMeshNodes(const TopoDS_Shape& shape, const DisplayMeshParams& params)
{
    // BUG-2624: the face count alone does not say what a mesh costs. One sphere face of 60 m radius under the
    // 2 mm cap is ~250k nodes (10 s of BRepMesh, 63-70 s on the GUI thread live). Per curved face: the chord
    // spacing a deflection d allows on radius R is sqrt(8 R d), the angular deflection a allows R a; when the
    // first is the smaller, the face's bounding-box diagonal over it, squared, is the node count to within a
    // small factor. Planar faces need no interior nodes and count as none. Freeform faces count by area
    // (BUG-4410, sampledFaceArea).
    if (shape.IsNull()) {
        return 0.0;
    }
    double deflection = Part::Tools::getDeflection(shape, params.deviation);
    if (params.maxDeflection > 0.0) {
        deflection = std::min(deflection, params.maxDeflection);
    }
    deflection = std::max(deflection, Precision::Confusion());
    deflection = thicknessCappedDeflection(shape, deflection);  // D51: the estimate meshes what the build meshes
    const double angle = std::max(Base::toRadians(params.effectiveAngularDeg()), 1e-3);
    double nodes = 0.0;
    for (TopExp_Explorer it(shape, TopAbs_FACE); it.More(); it.Next()) {
        const TopoDS_Face& face = TopoDS::Face(it.Current());
        BRepAdaptor_Surface surface(face, Standard_False);
        double radius = -1.0;
        switch (surface.GetType()) {
            case GeomAbs_Plane:
                continue;
            case GeomAbs_BezierSurface:
            case GeomAbs_BSplineSurface:
            case GeomAbs_SurfaceOfRevolution:
            case GeomAbs_SurfaceOfExtrusion:
            case GeomAbs_OffsetSurface:
            case GeomAbs_OtherSurface: {
                Bnd_Box box;
                BRepBndLib::Add(face, box, Standard_False);
                const double fallback = box.IsVoid() ? 0.0 : box.SquareExtent();
                nodes += sampledFaceArea(face, surface, fallback) / (deflection * deflection);
                continue;
            }
            case GeomAbs_Sphere:
                radius = surface.Sphere().Radius();
                break;
            case GeomAbs_Cylinder:
                radius = surface.Cylinder().Radius();
                break;
            default:
                break;
        }
        Bnd_Box box;
        BRepBndLib::Add(face, box, Standard_False);
        if (box.IsVoid()) {
            continue;
        }
        const double size = std::sqrt(box.SquareExtent());
        if (radius <= 0.0) {
            radius = size / 2.0;
        }
        // Only faces where the linear deflection is the finer limit grow with size; under the angular one a
        // face is a bounded few hundred nodes however large it is (and a small model stays on the GUI thread).
        const double spacing = std::sqrt(8.0 * radius * deflection);
        if (spacing > 0.0 && spacing < radius * angle) {
            const double across = size / spacing;
            nodes += across * across;
        }
    }
    return nodes;
}

std::shared_ptr<DisplayMesh> Part::buildDisplayMesh(
    const TopoDS_Shape& input,
    const DisplayMeshParams& params,
    bool copyFirst,
    bool deepCopyGeometry,
    const std::atomic<bool>* cancel,
    TopoDS_Shape* meshedCopy
)
{
    auto result = std::make_shared<DisplayMesh>();
    result->angularDeg = params.effectiveAngularDeg();
    if (Part::Tools::isShapeEmpty(input)) {
        return result;
    }
    const auto cancelled = [cancel] {
        return cancel && cancel->load(std::memory_order_relaxed);
    };

    TopoDS_Shape shape = input;
    auto stage = Clock::now();
    if (copyFirst) {
        // Mesh a private copy of the topology (the geometry is shared and only read, unless deepCopyGeometry):
        // OCCT meshing writes onto what it meshes, and the original belongs to the document.
        BRepBuilderAPI_Copy copier(input, deepCopyGeometry ? Standard_True : Standard_False, Standard_False);
        shape = copier.Shape();
    }
    result->timing.copyMs = msSince(stage);
    if (cancelled()) {
        return nullptr;
    }

    // calculating the deflection value
    stage = Clock::now();
    Standard_Real deflection = Part::Tools::getDeflection(shape, params.deviation);
    // BUG-2167: the display deflection grows with the bounding box, so on a 100 m model curves show as
    // metre-long straight segments; Mod/Part/MeshDeviationMaxAbsolute (mm, 0 = off) caps it.
    if (params.maxDeflection > 0.0) {
        deflection = std::min(deflection, params.maxDeflection);
    }
    // Since OCCT 7.6 a value of equal 0 is not allowed any more, this can happen if a single
    // vertex should be displayed.
    if (deflection < gp::Resolution()) {
        deflection = Precision::Confusion();
    }
    deflection = thicknessCappedDeflection(shape, deflection);  // D51 (BUG-3547): thin solids stop speckling
    result->deflection = deflection;
    result->timing.boundsMs = msSince(stage);

    IMeshTools_Parameters meshParams;
    meshParams.Deflection = deflection;
    meshParams.Relative = Standard_False;
    meshParams.Angle = Base::toRadians(params.effectiveAngularDeg());
    meshParams.InParallel = Standard_True;
    meshParams.AllowQualityDecrease = Standard_True;

    stage = Clock::now();
    if (!copyFirst) {
        // Clear triangulation and PCurves from geometry which can slow down the process
        BRepTools::Clean(shape, Standard_True);
    }
    if (cancel) {
        Handle(CancelIndicator) indicator = new CancelIndicator(cancel);
        BRepMesh_IncrementalMesh(shape, meshParams, indicator->Start());
    }
    else {
        BRepMesh_IncrementalMesh(shape, meshParams);
    }
    result->timing.meshMs = msSince(stage);
    if (cancelled()) {
        return nullptr;
    }
    if (copyFirst && meshedCopy) {
        *meshedCopy = shape;
    }

    stage = Clock::now();

    // We must reset the location here because the transformation data
    // are set in the placement property
    TopLoc_Location aLoc;
    shape.Location(aLoc);

    int numTriangles = 0, numNodes = 0, numNorms = 0, numFaces = 0;
    std::set<int> faceEdges;

    // count triangles and nodes in the mesh
    TopTools_IndexedMapOfShape faceMap;
    TopExp::MapShapes(shape, TopAbs_FACE, faceMap);
    for (int i = 1; i <= faceMap.Extent(); i++) {
        Handle(Poly_Triangulation) mesh = BRep_Tool::Triangulation(TopoDS::Face(faceMap(i)), aLoc);

        if (mesh.IsNull()) {
            mesh = Part::Tools::triangulationOfFace(TopoDS::Face(faceMap(i)));
        }

        // Note: we must also count empty faces
        if (!mesh.IsNull()) {
            numTriangles += mesh->NbTriangles();
            numNodes += mesh->NbNodes();
            numNorms += mesh->NbNodes();
        }

        TopExp_Explorer xp;
        for (xp.Init(faceMap(i), TopAbs_EDGE); xp.More(); xp.Next()) {
            faceEdges.insert(Part::ShapeMapHasher {}(xp.Current()));
        }
        numFaces++;
    }
    if (cancelled()) {
        return nullptr;
    }

    // get an indexed map of edges
    TopTools_IndexedMapOfShape edgeMap;
    TopExp::MapShapes(shape, TopAbs_EDGE, edgeMap);

    // key is the edge number, value the coord indexes. This is needed to keep the same order as
    // the edges.
    std::map<int, std::vector<int32_t>> lineSetMap;
    std::set<int> edgeIdxSet;

    // BUG-4102: the closing seam of a periodic face (a 360 deg revolve, a cylinder, a hole wall) is not a model
    // edge, so it is not drawn. Such an edge keeps its slot as a zero-length line (its first point twice), so every
    // other edge keeps its number and the seam draws nothing; the shape itself still has it. BUG-4124: never one
    // point: Coin's SoIndexedLineSet reads two indices per polyline, takes the -1 as a point and runs into the
    // next edge (a pick there read coords[-1] and crashed).
    std::set<int> seamEdges;
    {
        TopTools_IndexedDataMapOfShapeListOfShape edgeFaces;
        TopExp::MapShapesAndAncestors(shape, TopAbs_EDGE, TopAbs_FACE, edgeFaces);
        for (int i = 1; i <= edgeMap.Extent(); i++) {
            const TopoDS_Edge& aEdge = TopoDS::Edge(edgeMap(i));
            const int at = edgeFaces.FindIndex(aEdge);
            if (at == 0 || edgeFaces(at).IsEmpty()) {
                continue;
            }
            bool seam = true;
            for (TopTools_ListOfShape::Iterator it(edgeFaces(at)); it.More() && seam; it.Next()) {
                seam = BRep_Tool::IsClosed(aEdge, TopoDS::Face(it.Value()));
            }
            if (seam) {
                seamEdges.insert(i);
            }
        }
    }

    // count and index the edges
    for (int i = 1; i <= edgeMap.Extent(); i++) {
        edgeIdxSet.insert(i);

        const TopoDS_Edge& aEdge = TopoDS::Edge(edgeMap(i));
        TopLoc_Location aEdgeLoc;

        // handling of the free edge that are not associated to a face
        // Note: The assumption that if for an edge BRep_Tool::Polygon3D
        // returns a valid object is wrong. This e.g. happens for ruled
        // surfaces which gets created by two edges or wires.
        // So, we have to store the hashes of the edges associated to a face.
        // If the hash of a given edge is not in this list we know it's really
        // a free edge.
        int hash = Part::ShapeMapHasher {}(aEdge);
        if (faceEdges.find(hash) == faceEdges.end()) {
            Handle(Poly_Polygon3D) aPoly = Part::Tools::polygonOfEdge(aEdge, aEdgeLoc);
            if (!aPoly.IsNull()) {
                numNodes += aPoly->NbNodes();
            }
        }
    }

    // handling of the vertices
    TopTools_IndexedMapOfShape vertexMap;
    TopExp::MapShapes(shape, TopAbs_VERTEX, vertexMap);
    numNodes += vertexMap.Extent();

    // create memory for the nodes and indexes
    result->coords.assign(static_cast<size_t>(numNodes) * 3, 0.0f);
    result->normals.assign(static_cast<size_t>(numNorms) * 3, 0.0f);
    result->faceIndex.assign(static_cast<size_t>(numTriangles) * 4, 0);
    result->partIndex.assign(static_cast<size_t>(numFaces), 0);
    float* verts = result->coords.data();
    float* norms = result->normals.data();
    int32_t* index = result->faceIndex.data();
    int32_t* parts = result->partIndex.data();

    const auto setVert = [verts](int at, const gp_Pnt& p) {
        verts[3 * at] = static_cast<float>(p.X());
        verts[3 * at + 1] = static_cast<float>(p.Y());
        verts[3 * at + 2] = static_cast<float>(p.Z());
    };
    const auto addNormal = [norms](int at, const gp_Vec& v) {
        norms[3 * at] += static_cast<float>(v.X());
        norms[3 * at + 1] += static_cast<float>(v.Y());
        norms[3 * at + 2] += static_cast<float>(v.Z());
    };

    int ii = 0, faceNodeOffset = 0, faceTriaOffset = 0;
    for (int i = 1; i <= faceMap.Extent(); i++, ii++) {
        if ((i & 31) == 0 && cancelled()) {
            return nullptr;
        }
        TopLoc_Location faceLoc;
        const TopoDS_Face& actFace = TopoDS::Face(faceMap(i));
        // get the mesh of the shape
        Handle(Poly_Triangulation) mesh = BRep_Tool::Triangulation(actFace, faceLoc);
        if (mesh.IsNull()) {
            mesh = Part::Tools::triangulationOfFace(actFace);
        }
        if (mesh.IsNull()) {
            parts[ii] = 0;
            continue;
        }

        // getting the transformation of the shape/face
        gp_Trsf myTransf;
        Standard_Boolean identity = true;
        if (!faceLoc.IsIdentity()) {
            identity = false;
            myTransf = faceLoc.Transformation();
        }

        // getting size of node and triangle array of this face
        int nbNodesInFace = mesh->NbNodes();
        int nbTriInFace = mesh->NbTriangles();
        // check orientation
        TopAbs_Orientation orient = actFace.Orientation();

        // cycling through the poly mesh
        TColgp_Array1OfDir Normals(1, nbNodesInFace);
        if (params.normalsFromUV) {
            Part::Tools::getPointNormals(actFace, mesh, Normals);
        }

        for (int g = 1; g <= nbTriInFace; g++) {
            // Get the triangle
            Standard_Integer N1, N2, N3;
            mesh->Triangle(g).Get(N1, N2, N3);

            // change orientation of the triangle if the face is reversed
            if (orient != TopAbs_FORWARD) {
                Standard_Integer tmp = N1;
                N1 = N2;
                N2 = tmp;
            }

            // get the 3 points of this triangle
            gp_Pnt V1(mesh->Node(N1)), V2(mesh->Node(N2)), V3(mesh->Node(N3));

            // get the 3 normals of this triangle
            gp_Vec NV1, NV2, NV3;
            if (params.normalsFromUV) {
                NV1.SetXYZ(Normals(N1).XYZ());
                NV2.SetXYZ(Normals(N2).XYZ());
                NV3.SetXYZ(Normals(N3).XYZ());
            }
            else {
                gp_Vec v1(V1.XYZ());
                gp_Vec v2(V2.XYZ());
                gp_Vec v3(V3.XYZ());

                gp_Vec normal = (v2 - v1) ^ (v3 - v1);
                NV1 = normal;
                NV2 = normal;
                NV3 = normal;
            }

            // transform the vertices and normals to the place of the face
            if (!identity) {
                V1.Transform(myTransf);
                V2.Transform(myTransf);
                V3.Transform(myTransf);
                if (params.normalsFromUV) {
                    NV1.Transform(myTransf);
                    NV2.Transform(myTransf);
                    NV3.Transform(myTransf);
                }
            }

            // add the normals for all points of this triangle
            addNormal(faceNodeOffset + N1 - 1, NV1);
            addNormal(faceNodeOffset + N2 - 1, NV2);
            addNormal(faceNodeOffset + N3 - 1, NV3);

            // set the vertices
            setVert(faceNodeOffset + N1 - 1, V1);
            setVert(faceNodeOffset + N2 - 1, V2);
            setVert(faceNodeOffset + N3 - 1, V3);

            // set the index vector with the 3 point indexes and the end delimiter
            index[faceTriaOffset * 4 + 4 * (g - 1)] = faceNodeOffset + N1 - 1;
            index[faceTriaOffset * 4 + 4 * (g - 1) + 1] = faceNodeOffset + N2 - 1;
            index[faceTriaOffset * 4 + 4 * (g - 1) + 2] = faceNodeOffset + N3 - 1;
            index[faceTriaOffset * 4 + 4 * (g - 1) + 3] = -1;  // SO_END_FACE_INDEX
        }

        parts[ii] = nbTriInFace;  // new part

        // handling the edges lying on this face
        TopExp_Explorer Exp;
        for (Exp.Init(actFace, TopAbs_EDGE); Exp.More(); Exp.Next()) {
            const TopoDS_Edge& curEdge = TopoDS::Edge(Exp.Current());
            // get the overall index of this edge
            int edgeIndex = edgeMap.FindIndex(curEdge);
            // already processed this index ?
            if (edgeIdxSet.find(edgeIndex) != edgeIdxSet.end()) {

                // this holds the indices of the edge's triangulation to the current polygon
                Handle(Poly_PolygonOnTriangulation) aPoly
                    = BRep_Tool::PolygonOnTriangulation(curEdge, mesh, faceLoc);
                if (aPoly.IsNull()) {
                    continue;  // polygon does not exist
                }

                // getting the indexes of the edge polygon
                const TColStd_Array1OfInteger& indices = aPoly->Nodes();
                const bool seam = seamEdges.count(edgeIndex) > 0;
                const Standard_Integer last = seam ? indices.Lower() : indices.Upper();
                for (Standard_Integer k = indices.Lower(); k <= last; k++) {
                    int nodeIndex = indices(k);
                    int nodeAt = faceNodeOffset + nodeIndex - 1;
                    lineSetMap[edgeIndex].push_back(nodeAt);

                    // usually the coordinates for this edge are already set by the
                    // triangles of the face this edge belongs to. However, there are
                    // rare cases where some points are only referenced by the polygon
                    // but not by any triangle. Thus, we must apply the coordinates to
                    // make sure that everything is properly set.
                    gp_Pnt p(mesh->Node(nodeIndex));
                    if (!identity) {
                        p.Transform(myTransf);
                    }
                    setVert(nodeAt, p);
                }
                if (seam) {
                    lineSetMap[edgeIndex].push_back(lineSetMap[edgeIndex].back());  // BUG-4124
                }

                // remove the handled edge index from the set
                edgeIdxSet.erase(edgeIndex);
            }
        }

        // counting up the per Face offsets
        faceNodeOffset += nbNodesInFace;
        faceTriaOffset += nbTriInFace;
    }

    // handling of the free edges
    for (int i = 1; i <= edgeMap.Extent(); i++) {
        const TopoDS_Edge& aEdge = TopoDS::Edge(edgeMap(i));
        Standard_Boolean identity = true;
        gp_Trsf myTransf;
        TopLoc_Location edgeLoc;

        // handling of the free edge that are not associated to a face
        int hash = Part::ShapeMapHasher {}(aEdge);
        if (faceEdges.find(hash) == faceEdges.end()) {
            Handle(Poly_Polygon3D) aPoly = Part::Tools::polygonOfEdge(aEdge, edgeLoc);
            if (!aPoly.IsNull()) {
                if (!edgeLoc.IsIdentity()) {
                    identity = false;
                    myTransf = edgeLoc.Transformation();
                }

                const TColgp_Array1OfPnt& aNodes = aPoly->Nodes();
                int nbNodesInEdge = aPoly->NbNodes();

                gp_Pnt pnt;
                for (Standard_Integer j = 1; j <= nbNodesInEdge; j++) {
                    pnt = aNodes(j);
                    if (!identity) {
                        pnt.Transform(myTransf);
                    }
                    int nodeAt = faceNodeOffset + j - 1;
                    setVert(nodeAt, pnt);
                    lineSetMap[i].push_back(nodeAt);
                }

                faceNodeOffset += nbNodesInEdge;
            }
        }
    }

    result->vertexStart = faceNodeOffset;
    for (int i = 0; i < vertexMap.Extent(); i++) {
        const TopoDS_Vertex& aVertex = TopoDS::Vertex(vertexMap(i + 1));
        setVert(faceNodeOffset + i, BRep_Tool::Pnt(aVertex));
    }

    // normalize all normals (single precision like SbVec3f::normalize; a zero vector stays zero)
    for (int i = 0; i < numNorms; i++) {
        float* n = norms + 3 * i;
        const float len = std::sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
        if (len > 0.0f) {
            n[0] /= len;
            n[1] /= len;
            n[2] /= len;
        }
    }

    for (const auto& it : lineSetMap) {
        result->lineIndex.insert(result->lineIndex.end(), it.second.begin(), it.second.end());
        result->lineIndex.push_back(-1);
    }

    result->computeFaceBounds();
    result->timing.fillMs = msSince(stage);
    return result;
}

void DisplayMesh::computeFaceBounds()
{
    // the loop of SoBrepFaceSet::computeBBox, in the same float arithmetic and index order (bit-equal results)
    faceBoundsValid = false;
    const int64_t numcoords = static_cast<int64_t>(coords.size() / 3);
    float lo[3] = {0.0f, 0.0f, 0.0f};
    float hi[3] = {0.0f, 0.0f, 0.0f};
    float sum[3] = {0.0f, 0.0f, 0.0f};
    int32_t numpts = 0;
    for (const int32_t idx : faceIndex) {
        if (idx < 0) {
            continue;
        }
        if (idx >= numcoords) {
            return;
        }
        const float* v = coords.data() + 3 * static_cast<size_t>(idx);
        if (numpts == 0) {
            for (int k = 0; k < 3; ++k) {
                lo[k] = hi[k] = v[k];
            }
        }
        for (int k = 0; k < 3; ++k) {
            lo[k] = std::min(lo[k], v[k]);
            hi[k] = std::max(hi[k], v[k]);
            sum[k] += v[k];
        }
        ++numpts;
    }
    for (int k = 0; k < 3; ++k) {
        faceBounds[k] = lo[k];
        faceBounds[k + 3] = hi[k];
        faceSum[k] = sum[k];
    }
    faceCorners = numpts;
    faceBoundsValid = true;
}

// ---------------------------------------------------------------------------------------------------------
// cache

namespace
{
struct Key
{
    const void* tshape;
    int orientation;
    long long deviation, angular, cap;  // quantised to 1e-6
    bool normalsFromUV;

    bool operator==(const Key& o) const
    {
        return tshape == o.tshape && orientation == o.orientation && deviation == o.deviation
            && angular == o.angular && cap == o.cap && normalsFromUV == o.normalsFromUV;
    }
};

struct KeyHash
{
    size_t operator()(const Key& k) const
    {
        size_t h = std::hash<const void*> {}(k.tshape);
        const auto mix = [&h](size_t v) {
            h ^= v + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
        };
        mix(static_cast<size_t>(k.orientation));
        mix(static_cast<size_t>(k.deviation));
        mix(static_cast<size_t>(k.angular));
        mix(static_cast<size_t>(k.cap));
        mix(k.normalsFromUV ? 1u : 0u);
        return h;
    }
};

long long quantise(double v)
{
    return std::llround(v * 1e6);
}

Key makeKey(const TopoDS_Shape& shape, const DisplayMeshParams& p)
{
    // The top-level Location is not part of the key: buildDisplayMesh resets it. The Orientation is, since it
    // flips the winding of every face.
    return {
        shape.TShape().get(),
        static_cast<int>(shape.Orientation()),
        quantise(p.deviation),
        quantise(p.effectiveAngularDeg()),  // BUG-2268: equal meshes share an entry
        quantise(p.maxDeflection),
        p.normalsFromUV
    };
}

constexpr size_t kMaxEntries = 256;
}  // namespace

struct DisplayMeshCache::Impl
{
    struct Entry
    {
        Key key;
        TopoDS_Shape holder;  // keeps the TShape alive so its address cannot be reused by another shape
        std::shared_ptr<const DisplayMesh> mesh;
        size_t charge;
    };

    mutable std::mutex mutex;
    std::list<Entry> lru;  // most recently used first
    std::unordered_map<Key, std::list<Entry>::iterator, KeyHash> map;
    size_t budget = static_cast<size_t>(256) * 1024 * 1024;
    size_t used = 0;
    uint64_t hits = 0, misses = 0, evictions = 0;

    // The shape the entry pins is charged by estimate (arrays x 4 in all): TopoShape::getMemSize is not cheap.
    static size_t chargeOf(const DisplayMesh& m)
    {
        return m.bytes() * 4;
    }
    void erase(std::list<Entry>::iterator it, Released* released = nullptr)
    {
        used -= it->charge;
        map.erase(it->key);
        if (released) {
            released->emplace_back(std::move(it->holder), std::move(it->mesh));
        }
        lru.erase(it);
    }
    void trim(Released* released = nullptr)
    {
        while (!lru.empty() && (used > budget || lru.size() > kMaxEntries)) {
            erase(std::prev(lru.end()), released);
            evictions++;
        }
    }
};

DisplayMeshCache::DisplayMeshCache()
    : impl(new Impl)
{}

DisplayMeshCache::~DisplayMeshCache() = default;

DisplayMeshCache& DisplayMeshCache::instance()
{
    // never destroyed: entries release OCCT handles, which must not happen during static destruction
    static DisplayMeshCache* cache = new DisplayMeshCache;
    return *cache;
}

std::shared_ptr<const DisplayMesh> DisplayMeshCache::find(const TopoDS_Shape& shape, const DisplayMeshParams& params)
{
    if (shape.IsNull()) {
        return nullptr;
    }
    const Key key = makeKey(shape, params);
    std::lock_guard<std::mutex> lock(impl->mutex);
    auto it = impl->map.find(key);
    if (it == impl->map.end()) {
        impl->misses++;
        return nullptr;
    }
    impl->hits++;
    impl->lru.splice(impl->lru.begin(), impl->lru, it->second);
    return it->second->mesh;
}

void DisplayMeshCache::insert(
    const TopoDS_Shape& shape,
    const DisplayMeshParams& params,
    std::shared_ptr<const DisplayMesh> mesh,
    Released* released
)
{
    if (shape.IsNull() || !mesh) {
        return;
    }
    const Key key = makeKey(shape, params);
    std::lock_guard<std::mutex> lock(impl->mutex);
    if (impl->budget == 0) {
        return;
    }
    auto it = impl->map.find(key);
    if (it != impl->map.end()) {
        impl->erase(it->second, released);
    }
    impl->lru.push_front({key, shape, mesh, Impl::chargeOf(*mesh)});
    impl->map[key] = impl->lru.begin();
    impl->used += impl->lru.front().charge;
    impl->trim(released);
}

void DisplayMeshCache::setBudget(size_t bytes)
{
    std::lock_guard<std::mutex> lock(impl->mutex);
    impl->budget = bytes;
    impl->trim();
}

void DisplayMeshCache::purgeOrphans(Released* released)
{
    std::lock_guard<std::mutex> lock(impl->mutex);
    for (auto it = impl->lru.begin(); it != impl->lru.end();) {
        auto next = std::next(it);
        // the entry's own handle is the only reference left: no document or undo stack holds the shape
        if (it->holder.TShape()->GetRefCount() <= 1) {
            impl->erase(it, released);
        }
        it = next;
    }
}

void DisplayMeshCache::clear()
{
    std::lock_guard<std::mutex> lock(impl->mutex);
    impl->map.clear();
    impl->lru.clear();
    impl->used = 0;
}

DisplayMeshCache::Stats DisplayMeshCache::stats() const
{
    std::lock_guard<std::mutex> lock(impl->mutex);
    Stats s;
    s.entries = impl->lru.size();
    s.bytes = impl->used;
    s.budget = impl->budget;
    s.hits = impl->hits;
    s.misses = impl->misses;
    s.evictions = impl->evictions;
    return s;
}
