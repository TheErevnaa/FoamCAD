// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2013 Werner Mayer <wmayer[at]users.sourceforge.net>     *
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

#if defined(__MINGW32__)
# define WNT  // avoid conflict with GUID
#endif

#include <boost/algorithm/string/predicate.hpp>
#include <boost/range/adaptor/indexed.hpp>
#if defined(__clang__)
# pragma clang diagnostic push
# pragma clang diagnostic ignored "-Wextra-semi"
#endif
#include <Interface_Static.hxx>
#include <OSD_Exception.hxx>
#include <STEPCAFControl_Controller.hxx>
#include <TDataStd_Name.hxx>
#include <TopExp.hxx>
#include <TopExp_Explorer.hxx>
#include <TopTools_IndexedMapOfShape.hxx>
#include <Standard_Version.hxx>
#include <TColStd_IndexedDataMapOfStringString.hxx>
#include <TDocStd_Document.hxx>
#include <Transfer_TransientProcess.hxx>
#include <XCAFApp_Application.hxx>
#include <XCAFDoc_DocumentTool.hxx>
#include <XCAFDoc_LayerTool.hxx>
#include <XCAFDoc_ShapeTool.hxx>
#include <XSControl_TransferReader.hxx>
#include <XSControl_WorkSession.hxx>
#include <Message_ProgressRange.hxx>

#if defined(__clang__)
# pragma clang diagnostic pop
#endif

#include <algorithm>
#include <chrono>
#include "dxf/ImpExpDxf.h"
#include "SketchExportHelper.h"
#include <App/Application.h>
#include <App/Document.h>
#include <App/DocumentObjectPy.h>
#include <Base/Console.h>
#include <Base/PyWrapParseTupleAndKeywords.h>
#include <Mod/Part/App/ImportIges.h>
#include <Mod/Part/App/ImportStep.h>
#include <Mod/Part/App/Interface.h>
#include <Mod/Part/App/OCAF/ImportExportSettings.h>
#include <Mod/Part/App/PartFeature.h>
#include <Mod/Part/App/PartFeaturePy.h>
#include <Mod/Part/App/TopoShapePy.h>
#include <Mod/Part/App/encodeFilename.h>

#include "ImportOCAF2.h"
#include "ReaderGltf.h"
#include "ReaderIges.h"
#include "ReaderStep.h"
#include "WriterGltf.h"
#include "WriterIges.h"
#include "WriterStep.h"

namespace Import
{

// FoamCAD: per-face names (STEP representation item names) for export and
// import. Faces are matched by TShape, which XCAF keeps from the objects'
// shapes on export and FoamCAD keeps from the XCAF shapes on import.
using FaceNameMap = std::map<const TopoDS_TShape*, std::string>;

static int setStepStatic(const char* name, int value)
{
    STEPCAFControl_Controller::Init();
    int old = Interface_Static::IVal(name);
    Interface_Static::SetIVal(name, value);
    return old;
}

static void nameFaces(Handle(TDocStd_Document) hDoc, const FaceNameMap& names)
{
    Handle(XCAFDoc_ShapeTool) shapeTool = XCAFDoc_DocumentTool::ShapeTool(hDoc->Main());
    TDF_LabelSequence labels;
    shapeTool->GetShapes(labels);
    for (int i = 1; i <= labels.Length(); ++i) {
        TDF_Label label = labels.Value(i);
        if (!shapeTool->IsSimpleShape(label)) {
            continue;
        }
        TopTools_IndexedMapOfShape faces;
        TopExp::MapShapes(shapeTool->GetShape(label), TopAbs_FACE, faces);
        for (int j = 1; j <= faces.Extent(); ++j) {
            auto it = names.find(faces(j).TShape().get());
            if (it == names.end()) {
                continue;
            }
            TDF_Label sub;
            if (!shapeTool->FindSubShape(label, faces(j), sub)) {
                sub = shapeTool->AddSubShape(label, faces(j));
            }
            if (!sub.IsNull()) {
                TDataStd_Name::Set(sub, TCollection_ExtendedString(it->second.c_str(), true));
            }
        }
    }
}

// FoamCAD: presentation layers. The layer goes on the XCAF label of every
// simple shape that holds the layered feature's first face (same TShape
// matching as nameFaces), so the STEP writer emits a
// PRESENTATION_LAYER_ASSIGNMENT for it.
static void layerShapes(
    Handle(TDocStd_Document) hDoc,
    const std::vector<std::pair<const TopoDS_TShape*, std::string>>& layers
)
{
    Handle(XCAFDoc_ShapeTool) shapeTool = XCAFDoc_DocumentTool::ShapeTool(hDoc->Main());
    Handle(XCAFDoc_LayerTool) layerTool = XCAFDoc_DocumentTool::LayerTool(hDoc->Main());
    TDF_LabelSequence labels;
    shapeTool->GetShapes(labels);
    for (int i = 1; i <= labels.Length(); ++i) {
        TDF_Label label = labels.Value(i);
        if (!shapeTool->IsSimpleShape(label)) {
            continue;
        }
        TopTools_IndexedMapOfShape faces;
        TopExp::MapShapes(shapeTool->GetShape(label), TopAbs_FACE, faces);
        for (int j = 1; j <= faces.Extent(); ++j) {
            bool found = false;
            for (const auto& layer : layers) {
                if (layer.first == faces(j).TShape().get()) {
                    layerTool->SetLayer(
                        label,
                        TCollection_ExtendedString(layer.second.c_str(), true),
                        false
                    );
                    found = true;
                    break;
                }
            }
            if (found) {
                break;
            }
        }
    }
}

static FaceNameMap readFaceNames(Handle(TDocStd_Document) hDoc)
{
    FaceNameMap names;
    Handle(XCAFDoc_ShapeTool) shapeTool = XCAFDoc_DocumentTool::ShapeTool(hDoc->Main());
    TDF_LabelSequence labels;
    shapeTool->GetShapes(labels);
    for (int i = 1; i <= labels.Length(); ++i) {
        TDF_LabelSequence subs;
        shapeTool->GetSubShapes(labels.Value(i), subs);
        for (int j = 1; j <= subs.Length(); ++j) {
            Handle(TDataStd_Name) name;
            TopoDS_Shape face = shapeTool->GetShape(subs.Value(j));
            if (face.IsNull() || face.ShapeType() != TopAbs_FACE
                || !subs.Value(j).FindAttribute(TDataStd_Name::GetID(), name)) {
                continue;
            }
            // An empty name is no name; the ExtendedString converts to UTF-8.
            TCollection_AsciiString text(name->Get());
            if (text.Length() > 0) {
                names[face.TShape().get()] = text.ToCString();
            }
        }
    }
    return names;
}

// FoamCAD: XCAF curve colours per edge, keyed by TShape like the face names.
// A shape's own curve colour covers its edges; a sub-shape's overrides it
// (solids, then faces, then edges). A curve colour equal to the same label's
// surface colour is ignored, as ImportOCAF2 does.
using EdgeColourMap = std::map<const TopoDS_TShape*, Base::Color>;

static EdgeColourMap readEdgeColours(Handle(TDocStd_Document) hDoc)
{
    EdgeColourMap colours;
    Handle(XCAFDoc_ShapeTool) shapeTool = XCAFDoc_DocumentTool::ShapeTool(hDoc->Main());
    Handle(XCAFDoc_ColorTool) colorTool = XCAFDoc_DocumentTool::ColorTool(hDoc->Main());
    auto apply = [&](const TDF_Label& label) {
        Quantity_ColorRGBA curve, surface;
        TopoDS_Shape shape = shapeTool->GetShape(label);
        if (shape.IsNull() || !colorTool->GetColor(label, XCAFDoc_ColorCurv, curve)) {
            return;
        }
        if (shape.ShapeType() != TopAbs_EDGE && TopExp_Explorer(shape, TopAbs_FACE).More()
            && (colorTool->GetColor(label, XCAFDoc_ColorSurf, surface)
                || colorTool->GetColor(label, XCAFDoc_ColorGen, surface))
            && Tools::convertColor(surface) == Tools::convertColor(curve)) {
            return;
        }
        TopTools_IndexedMapOfShape edges;
        TopExp::MapShapes(shape, TopAbs_EDGE, edges);
        for (int k = 1; k <= edges.Extent(); ++k) {
            colours[edges(k).TShape().get()] = Tools::convertColor(curve);
        }
    };
    TDF_LabelSequence labels;
    shapeTool->GetShapes(labels);
    for (int i = 1; i <= labels.Length(); ++i) {
        if (!shapeTool->IsSimpleShape(labels.Value(i))) {
            continue;
        }
        apply(labels.Value(i));
        TDF_LabelSequence subs;
        shapeTool->GetSubShapes(labels.Value(i), subs);
        std::vector<TDF_Label> ordered;
        for (int j = 1; j <= subs.Length(); ++j) {
            if (!shapeTool->GetShape(subs.Value(j)).IsNull()) {
                ordered.push_back(subs.Value(j));
            }
        }
        std::stable_sort(ordered.begin(), ordered.end(), [&](const TDF_Label& a, const TDF_Label& b) {
            return shapeTool->GetShape(a).ShapeType() < shapeTool->GetShape(b).ShapeType();
        });
        for (const auto& sub : ordered) {
            apply(sub);
        }
    }
    return colours;
}

class Module: public Py::ExtensionModule<Module>
{
public:
    Module()
        : Py::ExtensionModule<Module>("Import")
    {
        add_keyword_method(
            "open",
            &Module::importer,
            "open(string) -- Open the file and create a new document."
        );
        add_keyword_method(
            "insert",
            &Module::importer,
            "insert(string,string) -- Insert the file into the given document."
        );
        add_keyword_method(
            "export",
            &Module::exporter,
            "export(list,string) -- Export a list of objects into a single file."
        );
        add_varargs_method(
            "readDXF",
            &Module::readDXF,
            "readDXF(filename,[document,ignore_errors,option_source]): Imports a "
            "DXF file into the given document. ignore_errors is True by default."
        );
        add_varargs_method(
            "writeDXFShape",
            &Module::writeDXFShape,
            "writeDXFShape([shape],filename [version,usePolyline,optionSource]): "
            "Exports Shape(s) to a DXF file."
        );
        add_varargs_method(
            "writeDXFObject",
            &Module::writeDXFObject,
            "writeDXFObject([objects],filename [,version,usePolyline,optionSource]): Exports "
            "DocumentObject(s) to a DXF file."
        );
        initialize("This module is the Import module.");  // register with Python
    }

    ~Module() override = default;

private:
    Py::Object importer(const Py::Tuple& args, const Py::Dict& kwds)
    {
        char* Name = nullptr;
        char* DocName = nullptr;
        PyObject* importHidden = Py_None;
        PyObject* merge = Py_None;
        PyObject* useLinkGroup = Py_None;
        int mode = -1;
        PyObject* pyfaceNames = Py_False;
        static const std::array<const char*, 8> kwd_list {
            "name", "docName", "importHidden", "merge", "useLinkGroup", "mode", "faceNames", nullptr
        };
        if (!Base::Wrapped_ParseTupleAndKeywords(
                args.ptr(),
                kwds.ptr(),
                "et|sO!O!O!iO!",
                kwd_list,
                "utf-8",
                &Name,
                &DocName,
                &PyBool_Type,
                &importHidden,
                &PyBool_Type,
                &merge,
                &PyBool_Type,
                &useLinkGroup,
                &mode,
                &PyBool_Type,
                &pyfaceNames
            )) {
            throw Py::Exception();
        }

        std::string Utf8Name = std::string(Name);
        PyMem_Free(Name);

        try {
            Base::FileInfo file(Utf8Name.c_str());

            App::Document* pcDoc = nullptr;
            if (DocName) {
                pcDoc = App::GetApplication().getDocument(DocName);
            }
            if (!pcDoc) {
                pcDoc = App::GetApplication().newDocument();
            }
            bool faceNames = Base::asBoolean(pyfaceNames);
            auto before = pcDoc->getObjects();

            Handle(XCAFApp_Application) hApp = XCAFApp_Application::GetApplication();
            Handle(TDocStd_Document) hDoc;
            hApp->NewDocument(TCollection_ExtendedString("MDTV-CAF"), hDoc);

            if (file.hasExtension({"stp", "step"})) {
                const char* readNames = "read.stepcaf.subshapes.name";
                int oldReadNames = faceNames ? setStepStatic(readNames, 1) : 0;
                try {
                    Import::ReaderStep reader(file);
                    reader.read(hDoc);
                    if (faceNames) {
                        Interface_Static::SetIVal(readNames, oldReadNames);
                    }
                }
                catch (OSD_Exception& e) {
                    if (faceNames) {
                        Interface_Static::SetIVal(readNames, oldReadNames);
                    }
                    Base::Console().error("%s\n", e.GetMessageString());
                    Base::Console().message("Try to load STEP file without colors...\n");

                    Part::ImportStepParts(pcDoc, Utf8Name.c_str());
                    pcDoc->recompute();
                }
            }
            else if (file.hasExtension({"igs", "iges"})) {
                try {
                    Import::ReaderIges reader(file);
                    reader.read(hDoc);
                }
                catch (OSD_Exception& e) {
                    Base::Console().error("%s\n", e.GetMessageString());
                    Base::Console().message("Try to load IGES file without colors...\n");

                    Part::ImportIgesParts(pcDoc, Utf8Name.c_str());
                    pcDoc->recompute();
                }
            }
            else if (file.hasExtension({"glb", "gltf"})) {
                Import::ReaderGltf reader(file);
                reader.read(hDoc);
            }
            else {
                throw Py::Exception(PyExc_IOError, "no supported file format");
            }

            ImportOCAFExt ocaf(hDoc, pcDoc, file.fileNamePure());
            ocaf.setImportOptions(ImportOCAFExt::customImportOptions());
            if (merge != Py_None) {
                ocaf.setMerge(Base::asBoolean(merge));
            }
            if (importHidden != Py_None) {
                ocaf.setImportHiddenObject(Base::asBoolean(importHidden));
            }
            if (useLinkGroup != Py_None) {
                ocaf.setUseLinkGroup(Base::asBoolean(useLinkGroup));
            }
            if (mode >= 0) {
                ocaf.setMode(mode);
            }
            ocaf.loadShapes();

            if (faceNames) {
                // FoamCAD: (feature, colours, per-face names, per-edge
                // colours) for every new feature that has any; "" is a face
                // with no name, [] a feature with no edge colour in the file.
                FaceNameMap names = readFaceNames(hDoc);
                EdgeColourMap edgeColours = readEdgeColours(hDoc);
                hApp->Close(hDoc);
                Py::List list;
                for (auto obj : pcDoc->getObjects()) {
                    auto part = dynamic_cast<Part::Feature*>(obj);
                    if (!part || std::find(before.begin(), before.end(), obj) != before.end()) {
                        continue;
                    }
                    TopTools_IndexedMapOfShape faces;
                    if (!part->Shape.getValue().IsNull()) {
                        TopExp::MapShapes(part->Shape.getValue(), TopAbs_FACE, faces);
                    }
                    Py::List faceList;
                    bool named = false;
                    for (int i = 1; i <= faces.Extent(); ++i) {
                        auto it = names.find(faces(i).TShape().get());
                        named = named || it != names.end();
                        faceList.append(Py::String(it != names.end() ? it->second : std::string()));
                    }
                    TopTools_IndexedMapOfShape edges;
                    if (!part->Shape.getValue().IsNull()) {
                        TopExp::MapShapes(part->Shape.getValue(), TopAbs_EDGE, edges);
                    }
                    std::vector<Base::Color> edgeList;
                    bool edged = false;
                    // An edge the file leaves uncoloured keeps the default line colour.
                    Base::Color plain = ImportOCAFExt::customImportOptions().defaultEdgeColor;
                    for (int i = 1; i <= edges.Extent(); ++i) {
                        auto it = edgeColours.find(edges(i).TShape().get());
                        edged = edged || it != edgeColours.end();
                        edgeList.push_back(it != edgeColours.end() ? it->second : plain);
                    }
                    auto colours = ocaf.partColors.find(part);
                    if (!named && !edged && colours == ocaf.partColors.end()) {
                        continue;
                    }
                    App::PropertyColorList colors, edgeColors;
                    if (colours != ocaf.partColors.end()) {
                        colors.setValues(colours->second);
                    }
                    if (edged) {
                        edgeColors.setValues(edgeList);
                    }
                    Py::Tuple tuple(4);
                    tuple.setItem(0, Py::asObject(part->getPyObject()));
                    tuple.setItem(1, Py::asObject(colors.getPyObject()));
                    tuple.setItem(2, faceList);
                    tuple.setItem(3, Py::asObject(edgeColors.getPyObject()));
                    list.append(tuple);
                }
                return list;  // NOLINT
            }

            hApp->Close(hDoc);

            if (!ocaf.partColors.empty()) {
                Py::List list;
                for (auto& it : ocaf.partColors) {
                    Py::Tuple tuple(2);
                    tuple.setItem(0, Py::asObject(it.first->getPyObject()));

                    App::PropertyColorList colors;
                    colors.setValues(it.second);
                    tuple.setItem(1, Py::asObject(colors.getPyObject()));

                    list.append(tuple);
                }

                return list;  // NOLINT
            }
        }
        catch (Standard_Failure& e) {
            throw Py::Exception(Base::PyExc_FC_GeneralError, e.GetMessageString());
        }
        catch (const Base::Exception& e) {
            e.setPyException();
            throw Py::Exception();
        }

        return Py::None();
    }
    Py::Object exporter(const Py::Tuple& args, const Py::Dict& kwds)
    {
        PyObject* object = nullptr;
        char* Name = nullptr;
        PyObject* pyexportHidden = Py_None;
        PyObject* pylegacy = Py_None;
        PyObject* pykeepPlacement = Py_None;
        PyObject* pyfaces = Py_None;
        PyObject* pystyles = Py_None;
        static const std::array<const char*, 8> kwd_list {
            "obj", "name", "exportHidden", "legacy", "keepPlacement", "faces", "styles", nullptr};
        if (!Base::Wrapped_ParseTupleAndKeywords(
                args.ptr(),
                kwds.ptr(),
                "Oet|O!O!O!OO",
                kwd_list,
                &object,
                "utf-8",
                &Name,
                &PyBool_Type,
                &pyexportHidden,
                &PyBool_Type,
                &pylegacy,
                &PyBool_Type,
                &pykeepPlacement,
                &pyfaces,
                &pystyles
            )) {
            throw Py::Exception();
        }

        std::string Utf8Name = std::string(Name);
        PyMem_Free(Name);

        // clang-format off
        // determine export options
        Part::OCAF::ImportExportSettings settings;

        bool legacyExport = (pylegacy         == Py_None ? settings.getExportLegacy()
                                                         : Base::asBoolean(pylegacy));
        bool exportHidden = (pyexportHidden   == Py_None ? settings.getExportHiddenObject()
                                                         : Base::asBoolean(pyexportHidden));
        bool keepPlacement = (pykeepPlacement == Py_None ? settings.getExportKeepPlacement()
                                                         : Base::asBoolean(pykeepPlacement));
        // clang-format on

        try {
            Py::Sequence list(object);
            std::vector<App::DocumentObject*> objs;
            std::map<Part::Feature*, std::vector<Base::Color>> partColor;
            for (Py::Sequence::iterator it = list.begin(); it != list.end(); ++it) {
                PyObject* item = (*it).ptr();
                if (PyObject_TypeCheck(item, &(App::DocumentObjectPy::Type))) {
                    auto pydoc = static_cast<App::DocumentObjectPy*>(item);
                    objs.push_back(pydoc->getDocumentObjectPtr());
                }
                else if (PyTuple_Check(item) && PyTuple_Size(item) == 2) {
                    Py::Tuple tuple(*it);
                    Py::Object item0 = tuple.getItem(0);
                    Py::Object item1 = tuple.getItem(1);
                    if (PyObject_TypeCheck(item0.ptr(), &(App::DocumentObjectPy::Type))) {
                        auto pydoc = static_cast<App::DocumentObjectPy*>(item0.ptr());
                        App::DocumentObject* obj = pydoc->getDocumentObjectPtr();
                        objs.push_back(obj);
                        if (Part::Feature* part = dynamic_cast<Part::Feature*>(obj)) {
                            App::PropertyColorList colors;
                            colors.setPyObject(item1.ptr());
                            partColor[part] = colors.getValues();
                        }
                    }
                }
            }
            // FoamCAD: faces=[(feature, colours, names)], for features anywhere
            // in the exported tree (also inside groups); not exported as roots.
            FaceNameMap faceNames;
            if (pyfaces != Py_None) {
                Py::Sequence faces(pyfaces);
                for (Py::Sequence::iterator it = faces.begin(); it != faces.end(); ++it) {
                    Py::Tuple tuple(*it);
                    Py::Object item0 = tuple.getItem(0);
                    if (!PyObject_TypeCheck(item0.ptr(), &(Part::PartFeaturePy::Type))) {
                        throw Py::TypeError("faces: expected (Part.Feature, colours, names)");
                    }
                    auto part = static_cast<Part::PartFeaturePy*>(item0.ptr())->getFeaturePtr();
                    Py::Sequence colours(tuple.getItem(1));
                    if (colours.size() > 0) {
                        App::PropertyColorList colors;
                        colors.setPyObject(colours.ptr());
                        partColor[part] = colors.getValues();
                    }
                    Py::Sequence names(tuple.getItem(2));
                    TopTools_IndexedMapOfShape faceMap;
                    TopExp::MapShapes(part->Shape.getValue(), TopAbs_FACE, faceMap);
                    for (int i = 1; i <= faceMap.Extent() && i <= (int)names.size(); ++i) {
                        std::string name = Py::String(names[i - 1]).as_std_string("utf-8");
                        if (!name.empty()) {
                            faceNames[faceMap(i).TShape().get()] = name;
                        }
                    }
                }
            }

            // FoamCAD: styles=[(object, kind, value)]: kind "edges" (a feature,
            // one colour per edge), "layer" (a feature, a layer name) or
            // "instance" (an App::Link, one colour for the whole occurrence).
            std::map<Part::Feature*, std::vector<Base::Color>> partEdgeColor;
            std::map<App::DocumentObject*, Base::Color> instanceColor;
            std::vector<std::pair<const TopoDS_TShape*, std::string>> layers;
            if (pystyles != Py_None) {
                Py::Sequence styles(pystyles);
                for (Py::Sequence::iterator it = styles.begin(); it != styles.end(); ++it) {
                    Py::Tuple tuple(*it);
                    Py::Object item0 = tuple.getItem(0);
                    if (!PyObject_TypeCheck(item0.ptr(), &(App::DocumentObjectPy::Type))) {
                        throw Py::TypeError("styles: expected (object, kind, value)");
                    }
                    auto obj = static_cast<App::DocumentObjectPy*>(item0.ptr())->getDocumentObjectPtr();
                    std::string kind = Py::String(tuple.getItem(1)).as_std_string("utf-8");
                    if (kind == "layer") {
                        auto part = dynamic_cast<Part::Feature*>(obj);
                        TopTools_IndexedMapOfShape faceMap;
                        if (part) {
                            TopExp::MapShapes(part->Shape.getValue(), TopAbs_FACE, faceMap);
                        }
                        if (faceMap.Extent() > 0) {
                            layers.emplace_back(
                                faceMap(1).TShape().get(),
                                Py::String(tuple.getItem(2)).as_std_string("utf-8")
                            );
                        }
                    }
                    else if (kind == "edges") {
                        if (auto part = dynamic_cast<Part::Feature*>(obj)) {
                            App::PropertyColorList colors;
                            colors.setPyObject(tuple.getItem(2).ptr());
                            partEdgeColor[part] = colors.getValues();
                        }
                    }
                    else if (kind == "instance") {
                        App::PropertyColorList colors;
                        colors.setPyObject(tuple.getItem(2).ptr());
                        if (!colors.getValues().empty()) {
                            instanceColor[obj] = colors.getValues().front();
                        }
                    }
                    else {
                        throw Py::ValueError("styles: kind must be edges, layer or instance");
                    }
                }
            }

            Handle(XCAFApp_Application) hApp = XCAFApp_Application::GetApplication();
            Handle(TDocStd_Document) hDoc;
            hApp->NewDocument(TCollection_ExtendedString("MDTV-CAF"), hDoc);

            auto getShapeColors = [partColor, partEdgeColor, instanceColor](
                                      App::DocumentObject* obj,
                                      const char* subname
                                  ) {
                std::map<std::string, Base::Color> cols;
                auto it = partColor.find(dynamic_cast<Part::Feature*>(obj));
                if (it != partColor.end() && boost::starts_with(subname, "Face")) {
                    const auto& colors = it->second;
                    std::string face("Face");
                    for (const auto& element : colors | boost::adaptors::indexed(1)) {
                        cols[face + std::to_string(element.index())] = element.value();
                    }
                }
                auto edges = partEdgeColor.find(dynamic_cast<Part::Feature*>(obj));
                if (edges != partEdgeColor.end() && boost::starts_with(subname, "Edge")) {
                    // An edge at the default line colour is left unstyled, as
                    // the reader gives an unstyled edge that colour.
                    Base::Color plain = ImportOCAFExt::customImportOptions().defaultEdgeColor;
                    std::string edge("Edge");
                    for (const auto& element : edges->second | boost::adaptors::indexed(1)) {
                        if (element.value() != plain) {
                            cols[edge + std::to_string(element.index())] = element.value();
                        }
                    }
                }
                auto instance = instanceColor.find(obj);
                if (instance != instanceColor.end() && boost::starts_with(subname, "Face")) {
                    // The bare key is the occurrence's own surface colour.
                    cols["Face"] = instance->second;
                }
                return cols;
            };

            Import::ExportOCAF2 ocaf(hDoc, getShapeColors);
            if (!legacyExport || !ocaf.canFallback(objs)) {
                ocaf.setExportOptions(ExportOCAF2::customExportOptions());
                ocaf.setExportHiddenObject(exportHidden);
                ocaf.setKeepPlacement(keepPlacement);

                ocaf.exportObjects(objs);
            }
            else {
                bool keepExplicitPlacement = true;
                ExportOCAFCmd ocaf(hDoc, keepExplicitPlacement);
                ocaf.setPartColorsMap(partColor);
                ocaf.exportObjects(objs);
            }

            if (!faceNames.empty()) {
                nameFaces(hDoc, faceNames);
            }
            if (!layers.empty()) {
                layerShapes(hDoc, layers);
            }

            Base::FileInfo file(Utf8Name.c_str());
            if (file.hasExtension({"stp", "step"})) {
                const char* writeNames = "write.stepcaf.subshapes.name";
                int oldWriteNames = setStepStatic(writeNames, faceNames.empty() ? 0 : 1);
                Import::WriterStep writer(file);
                try {
                    writer.write(hDoc);
                }
                catch (...) {
                    Interface_Static::SetIVal(writeNames, oldWriteNames);
                    throw;
                }
                Interface_Static::SetIVal(writeNames, oldWriteNames);
            }
            else if (file.hasExtension({"igs", "iges"})) {
                Import::WriterIges writer(file);
                writer.write(hDoc);
            }
            else if (file.hasExtension({"glb", "gltf"})) {
                Import::WriterGltf writer(file);
                writer.write(hDoc);
            }

            hApp->Close(hDoc);
        }
        catch (Standard_Failure& e) {
            throw Py::Exception(Base::PyExc_FC_GeneralError, e.GetMessageString());
        }
        catch (const Base::Exception& e) {
            e.setPyException();
            throw Py::Exception();
        }

        return Py::None();
    }

    // This readDXF method is an almost exact duplicate of the one in ImportGui::Module.
    // The only difference is the CDxfRead class derivation that is created.
    // It would seem desirable to have most of this code in just one place, passing it
    // e.g. a pointer to a function that does the 4 lines during the lifetime of the
    // CDxfRead object, but right now Import::Module and ImportGui::Module cannot see
    // each other's functions so this shared code would need some place to live where
    // both places could include a declaration.
    Py::Object readDXF(const Py::Tuple& args)
    {
        char* Name = nullptr;
        const char* DocName = nullptr;
        const char* optionSource = nullptr;
        std::string defaultOptions = "User parameter:BaseApp/Preferences/Mod/Draft";
        bool IgnoreErrors = true;
        if (!PyArg_ParseTuple(args.ptr(), "et|sbs", "utf-8", &Name, &DocName, &IgnoreErrors, &optionSource)) {
            throw Py::Exception();
        }

        std::string EncodedName = std::string(Name);
        PyMem_Free(Name);

        Base::FileInfo file(EncodedName.c_str());
        if (!file.exists()) {
            throw Py::RuntimeError("File doesn't exist");
        }

        if (optionSource) {
            defaultOptions = optionSource;
        }

        App::Document* pcDoc = nullptr;
        if (DocName) {
            pcDoc = App::GetApplication().getDocument(DocName);
        }
        else {
            pcDoc = App::GetApplication().getActiveDocument();
        }
        if (!pcDoc) {
            pcDoc = App::GetApplication().newDocument(DocName);
        }

        try {
            // read the DXF file
            ImpExpDxfRead dxf_file(EncodedName, pcDoc);
            dxf_file.setOptionSource(defaultOptions);
            dxf_file.setOptions();

            auto startTime = std::chrono::high_resolution_clock::now();
            dxf_file.DoRead(IgnoreErrors);
            auto endTime = std::chrono::high_resolution_clock::now();
            std::chrono::duration<double> elapsed = endTime - startTime;
            dxf_file.setImportTime(elapsed.count());

            pcDoc->recompute();
            return dxf_file.getStatsAsPyObject();
        }
        catch (const Standard_Failure& e) {
            throw Py::RuntimeError(e.GetMessageString());
        }
        catch (const Base::Exception& e) {
            throw Py::RuntimeError(e.what());
        }
    }


    Py::Object writeDXFShape(const Py::Tuple& args)
    {
        Base::Console().message("Imp:writeDXFShape()\n");
        PyObject* shapeObj = nullptr;
        char* fname = nullptr;
        std::string filePath;
        std::string layerName;
        const char* optionSource = nullptr;
        std::string defaultOptions = "User parameter:BaseApp/Preferences/Mod/Draft";
        int versionParm = -1;
        bool versionOverride = false;
        bool polyOverride = false;
        PyObject* usePolyline = Py_False;

        // handle list of shapes
        if (PyArg_ParseTuple(
                args.ptr(),
                "O!et|iOs",
                &(PyList_Type),
                &shapeObj,
                "utf-8",
                &fname,
                &versionParm,
                &usePolyline,
                &optionSource
            )) {
            filePath = std::string(fname);
            layerName = "none";
            PyMem_Free(fname);

            if ((versionParm == 12) || (versionParm == 14)) {
                versionOverride = true;
            }
            if (usePolyline == Py_True) {
                polyOverride = true;
            }
            if (optionSource) {
                defaultOptions = optionSource;
            }

            try {
                ImpExpDxfWrite writer(filePath);
                writer.setOptionSource(defaultOptions);
                writer.setOptions();
                if (versionOverride) {
                    writer.setVersion(versionParm);
                }
                writer.setPolyOverride(polyOverride);
                writer.setLayerName(layerName);
                writer.init();
                Py::Sequence list(shapeObj);
                for (Py::Sequence::iterator it = list.begin(); it != list.end(); ++it) {
                    if (PyObject_TypeCheck((*it).ptr(), &(Part::TopoShapePy::Type))) {
                        Part::TopoShape* ts
                            = static_cast<Part::TopoShapePy*>((*it).ptr())->getTopoShapePtr();
                        TopoDS_Shape shape = ts->getShape();
                        writer.exportShape(shape);
                    }
                }
                writer.endRun();
                return Py::None();
            }
            catch (const Base::Exception& e) {
                throw Py::RuntimeError(e.what());
            }
        }

        PyErr_Clear();
        if (PyArg_ParseTuple(
                args.ptr(),
                "O!et|iOs",
                &(Part::TopoShapePy::Type),
                &shapeObj,
                "utf-8",
                &fname,
                &versionParm,
                &usePolyline,
                &optionSource
            )) {
            filePath = std::string(fname);
            layerName = "none";
            PyMem_Free(fname);

            if ((versionParm == 12) || (versionParm == 14)) {
                versionOverride = true;
            }
            if (usePolyline == Py_True) {
                polyOverride = true;
            }
            if (optionSource) {
                defaultOptions = optionSource;
            }

            try {
                ImpExpDxfWrite writer(filePath);
                writer.setOptionSource(defaultOptions);
                writer.setOptions();
                if (versionOverride) {
                    writer.setVersion(versionParm);
                }
                writer.setPolyOverride(polyOverride);
                writer.setLayerName(layerName);
                writer.init();
                Part::TopoShape* obj = static_cast<Part::TopoShapePy*>(shapeObj)->getTopoShapePtr();
                TopoDS_Shape shape = obj->getShape();
                writer.exportShape(shape);
                writer.endRun();
                return Py::None();
            }
            catch (const Base::Exception& e) {
                throw Py::RuntimeError(e.what());
            }
        }

        throw Py::TypeError("expected ([Shape],path");
    }

    Py::Object writeDXFObject(const Py::Tuple& args)
    {
        PyObject* docObj = nullptr;
        char* fname = nullptr;
        std::string filePath;
        std::string layerName;
        const char* optionSource = nullptr;
        std::string defaultOptions = "User parameter:BaseApp/Preferences/Mod/Draft";
        int versionParm = -1;
        bool versionOverride = false;
        bool polyOverride = false;
        PyObject* usePolyline = Py_False;

        if (PyArg_ParseTuple(
                args.ptr(),
                "O!et|iOs",
                &(PyList_Type),
                &docObj,
                "utf-8",
                &fname,
                &versionParm,
                &usePolyline,
                &optionSource
            )) {
            filePath = std::string(fname);
            layerName = "none";
            PyMem_Free(fname);

            if ((versionParm == 12) || (versionParm == 14)) {
                versionOverride = true;
            }
            if (usePolyline == Py_True) {
                polyOverride = true;
            }

            if (optionSource) {
                defaultOptions = optionSource;
            }

            try {
                ImpExpDxfWrite writer(filePath);
                writer.setOptionSource(defaultOptions);
                writer.setOptions();
                if (versionOverride) {
                    writer.setVersion(versionParm);
                }
                writer.setPolyOverride(polyOverride);
                writer.setLayerName(layerName);
                writer.init();
                Py::Sequence list(docObj);
                for (Py::Sequence::iterator it = list.begin(); it != list.end(); ++it) {
                    if (PyObject_TypeCheck((*it).ptr(), &(Part::PartFeaturePy::Type))) {
                        PyObject* item = (*it).ptr();
                        App::DocumentObject* obj
                            = static_cast<App::DocumentObjectPy*>(item)->getDocumentObjectPtr();
                        layerName = obj->getNameInDocument();
                        writer.setLayerName(layerName);
                        TopoDS_Shape shapeToExport;
                        if (SketchExportHelper::isSketch(obj)) {
                            // project sketch along sketch Z via hlrProjector to get geometry on XY
                            // plane
                            shapeToExport = SketchExportHelper::getFlatSketchXY(obj);
                        }
                        else {
                            // do we know that obj is a Part::Feature? is this checked somewhere
                            // before this? this should be a located shape??
                            Part::Feature* part = static_cast<Part::Feature*>(obj);
                            shapeToExport = part->Shape.getValue();
                        }
                        writer.exportShape(shapeToExport);
                    }
                }
                writer.endRun();
                return Py::None();
            }
            catch (const Base::Exception& e) {
                throw Py::RuntimeError(e.what());
            }
        }

        PyErr_Clear();
        if (PyArg_ParseTuple(
                args.ptr(),
                "O!et|iOs",
                &(App::DocumentObjectPy::Type),
                &docObj,
                "utf-8",
                &fname,
                &versionParm,
                &usePolyline,
                &optionSource
            )) {
            filePath = std::string(fname);
            layerName = "none";
            PyMem_Free(fname);
            App::DocumentObject* obj
                = static_cast<App::DocumentObjectPy*>(docObj)->getDocumentObjectPtr();
            Base::Console().message("Imp:writeDXFObject - docObj: %s\n", obj->getNameInDocument());

            if ((versionParm == 12) || (versionParm == 14)) {
                versionOverride = true;
            }
            if (usePolyline == Py_True) {
                polyOverride = true;
            }

            if (optionSource) {
                defaultOptions = optionSource;
            }

            try {
                ImpExpDxfWrite writer(filePath);
                writer.setOptionSource(defaultOptions);
                writer.setOptions();
                if (versionOverride) {
                    writer.setVersion(versionParm);
                }
                writer.setPolyOverride(polyOverride);
                writer.setLayerName(layerName);
                writer.init();
                App::DocumentObject* obj
                    = static_cast<App::DocumentObjectPy*>(docObj)->getDocumentObjectPtr();
                layerName = obj->getNameInDocument();
                writer.setLayerName(layerName);
                TopoDS_Shape shapeToExport;
                if (SketchExportHelper::isSketch(obj)) {
                    // project sketch along sketch Z via hlrProjector to get geometry on XY plane
                    shapeToExport = SketchExportHelper::getFlatSketchXY(obj);
                }
                else {
                    // TODO: do we know that obj is a Part::Feature? is this checked somewhere
                    // before this?
                    // TODO: this should be a located shape??
                    Part::Feature* part = static_cast<Part::Feature*>(obj);
                    shapeToExport = part->Shape.getValue();
                }
                writer.exportShape(shapeToExport);
                writer.endRun();
                return Py::None();
            }
            catch (const Base::Exception& e) {
                throw Py::RuntimeError(e.what());
            }
        }

        throw Py::TypeError("expected ([DocObject],path");
    }
};


PyObject* initModule()
{
    return Base::Interpreter().addModule(new Module);
}

}  // namespace Import
