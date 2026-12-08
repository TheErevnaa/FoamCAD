// SPDX-License-Identifier: LGPL-2.1-or-later

/***************************************************************************
 *   Copyright (c) 2023 Werner Mayer <wmayer[at]users.sourceforge.net>     *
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


#include <map>

#include <Interface_InterfaceModel.hxx>
#include <Interface_Static.hxx>
#include <Standard_Version.hxx>
#include <STEPCAFControl_Reader.hxx>
#include <StepShape_BrepWithVoids.hxx>
#include <StepShape_ClosedShell.hxx>
#include <StepShape_Face.hxx>
#include <StepShape_OrientedClosedShell.hxx>
#include <TCollection_ExtendedString.hxx>
#include <TCollection_HAsciiString.hxx>
#include <TDataStd_Name.hxx>
#include <TDF_LabelSequence.hxx>
#include <TopExp.hxx>
#include <TopTools_IndexedMapOfShape.hxx>
#include <TopoDS_Shape.hxx>
#include <TransferBRep.hxx>
#include <Transfer_TransientProcess.hxx>
#include <XCAFDoc_DocumentTool.hxx>
#include <XCAFDoc_ShapeTool.hxx>
#include <XSControl_TransferReader.hxx>
#include <XSControl_WorkSession.hxx>


#include "ReaderStep.h"
#include <Base/Exception.h>
#include <Mod/Part/App/encodeFilename.h>

using namespace Import;

namespace
{
// FoamCAD (BUG-4594): STEPCAFControl_Reader gives a face its name from its STEP representation item only for the
// faces of a solid's outer shell (ExpandManifoldSolidBrep reads Outer()); the inner shells of a BREP_WITH_VOIDS,
// a fluid domain's cavity, were read without their names, although the file carries them. With sub-shape names
// on (read.stepcaf.subshapes.name), the void faces' names are put on their XDE sub-shape labels here, the way the
// reader names the outer faces.
void nameVoidFaces(const STEPCAFControl_Reader& reader, const Handle(TDocStd_Document)& hDoc)
{
    Handle(XSControl_WorkSession) ws = reader.Reader().WS();
    if (ws.IsNull() || ws->TransferReader().IsNull()) {
        return;
    }
    Handle(Interface_InterfaceModel) model = ws->Model();
    if (model.IsNull()) {
        return;
    }
    Handle(Transfer_TransientProcess) tp = ws->TransferReader()->TransientProcess();
    if (tp.IsNull()) {
        return;
    }
    std::map<const TopoDS_TShape*, TCollection_ExtendedString> names;
    for (int i = 1; i <= model->NbEntities(); ++i) {
        Handle(StepShape_BrepWithVoids) solid = Handle(StepShape_BrepWithVoids)::DownCast(model->Value(i));
        if (solid.IsNull()) {
            continue;
        }
        for (int v = 1; v <= solid->NbVoids(); ++v) {
            Handle(StepShape_OrientedClosedShell) oriented = solid->VoidsValue(v);
            if (oriented.IsNull()) {
                continue;
            }
            Handle(StepShape_ClosedShell) shell = oriented->ClosedShellElement();
            if (shell.IsNull()) {
                continue;
            }
            for (int f = 1; f <= shell->NbCfsFaces(); ++f) {
                Handle(StepShape_Face) face = shell->CfsFacesValue(f);
                if (face.IsNull() || face->Name().IsNull() || face->Name()->IsEmpty()) {
                    continue;
                }
                TopoDS_Shape shape = TransferBRep::ShapeResult(tp, face);
                if (!shape.IsNull()) {
                    names[shape.TShape().get()] =
                        TCollection_ExtendedString(face->Name()->ToCString(), true);
                }
            }
        }
    }
    if (names.empty()) {
        return;
    }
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
            Handle(TDataStd_Name) existing;
            if (shapeTool->FindSubShape(label, faces(j), sub)
                && sub.FindAttribute(TDataStd_Name::GetID(), existing)) {
                continue;  // named already (a reader that expands the voids itself)
            }
            if (sub.IsNull()) {
                sub = shapeTool->AddSubShape(label, faces(j));
            }
            if (!sub.IsNull()) {
                TDataStd_Name::Set(sub, it->second);
            }
        }
    }
}
}  // namespace

ReaderStep::ReaderStep(const Base::FileInfo& file)  // NOLINT
    : file {file}
{
#if OCC_VERSION_HEX >= 0x070800
    codePage = Resource_FormatType_UTF8;
#endif
}

void ReaderStep::read(Handle(TDocStd_Document) hDoc)  // NOLINT
{
    std::string utf8Name = file.filePath();
    std::string name8bit = Part::encodeFilename(utf8Name);
    STEPCAFControl_Reader aReader;
    aReader.SetColorMode(true);
    aReader.SetNameMode(true);
    aReader.SetLayerMode(true);
    aReader.SetSHUOMode(true);
#if OCC_VERSION_HEX < 0x070800
    if (aReader.ReadFile(name8bit.c_str()) != IFSelect_RetDone) {
#else
    Handle(StepData_StepModel) aStepModel = new StepData_StepModel;
    aStepModel->InternalParameters.InitFromStatic();
    aStepModel->SetSourceCodePage(codePage);
    if (aReader.ReadFile(name8bit.c_str(), aStepModel->InternalParameters) != IFSelect_RetDone) {
#endif
        throw Base::FileException("Cannot read STEP file", file);
    }

    aReader.Transfer(hDoc);
    if (Interface_Static::IVal("read.stepcaf.subshapes.name") != 0) {
        nameVoidFaces(aReader, hDoc);  // BUG-4594
    }
}
