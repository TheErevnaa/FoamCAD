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


#include <IGESControl_Controller.hxx>
#include <IGESCAFControl_Writer.hxx>
#include <IGESData_GlobalSection.hxx>
#include <IGESData_IGESModel.hxx>
#include <IGESToBRep_Actor.hxx>
#include <IGESBasic_Group.hxx>
#include <IGESBasic_Name.hxx>
#include <IGESData_HArray1OfIGESEntity.hxx>
#include <Interface_EntityIterator.hxx>
#include <IGESData_IGESEntity.hxx>
#include <TDataStd_Name.hxx>
#include <TDF_LabelSequence.hxx>
#include <TopExp_Explorer.hxx>
#include <TopLoc_Location.hxx>
#include <TransferBRep.hxx>
#include <TransferBRep_ShapeMapper.hxx>
#include <Transfer_FinderProcess.hxx>
#include <XCAFDoc_DocumentTool.hxx>
#include <XCAFDoc_ShapeTool.hxx>


#include <algorithm>
#include <map>
#include <set>
#include <vector>

#include "WriterIges.h"
#include <Base/Exception.h>
#include <App/Application.h>
#include <Mod/Part/App/encodeFilename.h>
#include <Mod/Part/App/Interface.h>

using namespace Import;

// FoamCAD: OCCT 7.8 IGESCAFControl_Writer names the sub-shapes (region faces)
// of a root simple shape only. Name those of the shapes placed in an assembly
// too, as the 406 form 15 name property of the face entity the writer made.
static void nameSubShapes(IGESCAFControl_Writer& writer, const TDF_Label& label,
                          const TopLoc_Location& location)
{
    TDF_Label referred;
    if (XCAFDoc_ShapeTool::IsReference(label)
        && XCAFDoc_ShapeTool::GetReferredShape(label, referred)) {
        nameSubShapes(writer, referred, location * XCAFDoc_ShapeTool::GetLocation(label));
        return;
    }
    TDF_LabelSequence children;
    if (XCAFDoc_ShapeTool::IsAssembly(label)) {
        XCAFDoc_ShapeTool::GetComponents(label, children);
        for (int i = 1; i <= children.Length(); ++i) {
            nameSubShapes(writer, children.Value(i), location);
        }
        return;
    }
    XCAFDoc_ShapeTool::GetSubShapes(label, children);
    for (int i = 1; i <= children.Length(); ++i) {
        Handle(TDataStd_Name) name;
        if (!children.Value(i).FindAttribute(TDataStd_Name::GetID(), name)) {
            continue;
        }
        TopoDS_Shape shape = XCAFDoc_ShapeTool::GetShape(children.Value(i)).Moved(location);
        Handle(Transfer_FinderProcess) process = writer.TransferProcess();
        Handle(IGESData_IGESEntity) entity;
        if (!process->FindTypedTransient(TransferBRep::ShapeMapper(process, shape),
                                         STANDARD_TYPE(IGESData_IGESEntity),
                                         entity)) {
            continue;
        }
        bool named = false;
        for (Interface_EntityIterator it = entity->Properties(); it.More() && !named; it.Next()) {
            named = it.Value()->IsKind(STANDARD_TYPE(IGESBasic_Name));
        }
        if (!named) {
            Handle(IGESBasic_Name) property = new IGESBasic_Name;
            property->Init(1, new TCollection_HAsciiString(name->Get()));
            entity->AddProperty(property);
            writer.Model()->AddWithRefs(property);
        }
    }
}

// FoamCAD (ISSUE-26): OCCT 7.8 writes an assembly as one flat 402 group of
// solids (BRepToIGES_BREntity::TransferCompound explores the solids), so a
// sub-assembly and a compound-shaped body leave no entity to name, and a body
// the shape processing rebuilt (a Part::Cylinder) is not found by its shape.
// Rebuild the product tree as nested, named 402 groups: a body is the entity
// its shape maps to, else the groups that hold exactly its faces.
namespace
{
class IgesTree
{
public:
    explicit IgesTree(IGESCAFControl_Writer& writer)
        : writer(writer)
    {
        Handle(IGESData_IGESModel) model = writer.Model();
        for (int i = 1; i <= model->NbEntities(); ++i) {
            Handle(IGESBasic_Group) group = Handle(IGESBasic_Group)::DownCast(model->Entity(i));
            if (!group.IsNull()) {
                for (int j = 1; j <= group->NbEntities(); ++j) {
                    parents[group->Entity(j).get()] = group;
                }
            }
        }
    }

    // The root assembly: its own entity keeps OCCT's name; its components
    // are regrouped inside it.
    void root(const TDF_Label& label)
    {
        TopoDS_Shape shape = XCAFDoc_ShapeTool::GetShape(label);
        top = find(shape);
        // The flat group holds one entity per solid, in explorer order. Keep
        // that pairing when every solid whose faces map agrees with it: it
        // finds a body whose faces the shape processing rebuilt.
        Handle(IGESBasic_Group) flat = Handle(IGESBasic_Group)::DownCast(top);
        std::vector<std::pair<TopoDS_Shape, Handle(IGESData_IGESEntity)>> pairs;
        for (TopExp_Explorer ex(shape, TopAbs_SOLID); ex.More() && !flat.IsNull(); ex.Next()) {
            if (static_cast<int>(pairs.size()) == flat->NbEntities()) {
                return visitAll(label);
            }
            Handle(IGESData_IGESEntity) entity = flat->Entity(static_cast<int>(pairs.size()) + 1);
            std::set<const Standard_Transient*> under;
            leaves(entity, under);
            for (TopExp_Explorer face(ex.Current(), TopAbs_FACE); face.More(); face.Next()) {
                Handle(IGESData_IGESEntity) mapped = find(face.Current());
                if (!mapped.IsNull() && under.count(mapped.get()) == 0) {
                    return visitAll(label);
                }
            }
            pairs.emplace_back(ex.Current(), entity);
        }
        solids = pairs;
        visitAll(label);
    }

private:
    void visitAll(const TDF_Label& label)
    {
        TDF_LabelSequence children;
        XCAFDoc_ShapeTool::GetComponents(label, children);
        for (int i = 1; i <= children.Length(); ++i) {
            visit(children.Value(i), TopLoc_Location(), nullptr);
        }
    }

    Handle(IGESData_IGESEntity) find(const TopoDS_Shape& shape) const
    {
        Handle(Transfer_FinderProcess) process = writer.TransferProcess();
        Handle(IGESData_IGESEntity) entity;
        process->FindTypedTransient(TransferBRep::ShapeMapper(process, shape),
                                    STANDARD_TYPE(IGESData_IGESEntity),
                                    entity);
        return entity;
    }

    void leaves(const Handle(IGESData_IGESEntity)& entity,
                std::set<const Standard_Transient*>& out) const
    {
        Handle(IGESBasic_Group) group = Handle(IGESBasic_Group)::DownCast(entity);
        if (group.IsNull()) {
            out.insert(entity.get());
            return;
        }
        for (int j = 1; j <= group->NbEntities(); ++j) {
            leaves(group->Entity(j), out);
        }
    }

    static void name(const Handle(IGESData_IGESEntity)& entity, const TDF_Label& label,
                     const Handle(IGESData_IGESModel)& model)
    {
        Handle(TDataStd_Name) text;
        if (entity.IsNull() || !label.FindAttribute(TDataStd_Name::GetID(), text)) {
            return;
        }
        for (Interface_EntityIterator it = entity->Properties(); it.More(); it.Next()) {
            if (it.Value()->IsKind(STANDARD_TYPE(IGESBasic_Name))) {
                return;
            }
        }
        Handle(IGESBasic_Name) property = new IGESBasic_Name;
        property->Init(1, new TCollection_HAsciiString(text->Get()));
        entity->AddProperty(property);
        model->AddWithRefs(property);
    }

    // A new group holding *members*, put where the first of them was.
    Handle(IGESData_IGESEntity) group(const std::vector<Handle(IGESData_IGESEntity)>& members)
    {
        Handle(IGESData_HArray1OfIGESEntity) array =
            new IGESData_HArray1OfIGESEntity(1, static_cast<int>(members.size()));
        for (size_t i = 0; i < members.size(); ++i) {
            array->SetValue(static_cast<int>(i) + 1, members[i]);
        }
        Handle(IGESBasic_Group) made = new IGESBasic_Group;
        made->Init(array);
        Handle(IGESBasic_Group) home;
        for (const auto& member : members) {
            auto found = parents.find(member.get());
            if (found == parents.end()) {
                continue;
            }
            Handle(IGESBasic_Group) parent = found->second;
            std::vector<Handle(IGESData_IGESEntity)> kept;
            for (int j = 1; j <= parent->NbEntities(); ++j) {
                Handle(IGESData_IGESEntity) item = parent->Entity(j);
                if (item != member) {
                    kept.push_back(item);
                }
                else if (home.IsNull()) {
                    kept.push_back(made);
                    home = parent;
                }
            }
            Handle(IGESData_HArray1OfIGESEntity) rest =
                new IGESData_HArray1OfIGESEntity(1, static_cast<int>(kept.size()));
            for (size_t i = 0; i < kept.size(); ++i) {
                rest->SetValue(static_cast<int>(i) + 1, kept[i]);
            }
            parent->Init(rest);
        }
        for (const auto& member : members) {
            parents[member.get()] = made;
        }
        if (!home.IsNull()) {
            parents[made.get()] = home;
        }
        writer.Model()->AddWithRefs(made);
        return made;
    }

    // The entity of a body: its shape's, else the groups covering its faces.
    Handle(IGESData_IGESEntity) body(const TopoDS_Shape& shape)
    {
        Handle(IGESData_IGESEntity) direct = find(shape);
        if (!direct.IsNull() && (shape.ShapeType() != TopAbs_COMPOUND
                                 || !Handle(IGESBasic_Group)::DownCast(direct).IsNull())) {
            return direct;
        }
        std::set<const Standard_Transient*> faces;
        std::vector<Handle(IGESData_IGESEntity)> found;
        for (TopExp_Explorer ex(shape, TopAbs_FACE); ex.More(); ex.Next()) {
            Handle(IGESData_IGESEntity) face = find(ex.Current());
            if (face.IsNull()) {
                return bySolid(shape);
            }
            faces.insert(face.get());
            found.push_back(face);
        }
        std::vector<Handle(IGESData_IGESEntity)> cover;
        for (Handle(IGESData_IGESEntity) node : found) {
            for (;;) {
                auto up = parents.find(node.get());
                if (up == parents.end() || up->second == top) {
                    break;
                }
                std::set<const Standard_Transient*> under;
                leaves(up->second, under);
                if (!std::includes(faces.begin(), faces.end(), under.begin(), under.end())) {
                    break;
                }
                node = up->second;
            }
            if (std::find(cover.begin(), cover.end(), node) == cover.end()) {
                cover.push_back(node);
            }
        }
        if (cover.empty()) {
            return {};
        }
        return cover.size() == 1 ? cover.front() : group(cover);
    }

    // The entities the flat group paired with the solids of *shape*, when
    // its faces all lie in those solids.
    Handle(IGESData_IGESEntity) bySolid(const TopoDS_Shape& shape)
    {
        std::vector<Handle(IGESData_IGESEntity)> cover;
        int faces = 0;
        for (TopExp_Explorer ex(shape, TopAbs_SOLID); ex.More(); ex.Next()) {
            auto pair = std::find_if(solids.begin(), solids.end(), [&](const auto& item) {
                return item.first.IsSame(ex.Current());
            });
            if (pair == solids.end()) {
                return {};
            }
            cover.push_back(pair->second);
            for (TopExp_Explorer face(ex.Current(), TopAbs_FACE); face.More(); face.Next()) {
                ++faces;
            }
        }
        int all = 0;
        for (TopExp_Explorer face(shape, TopAbs_FACE); face.More(); face.Next()) {
            ++all;
        }
        if (cover.empty() || faces != all) {
            return {};
        }
        return cover.size() == 1 ? cover.front() : group(cover);
    }

    Handle(IGESData_IGESEntity) visit(const TDF_Label& label, const TopLoc_Location& location,
                                      const TDF_Label* named)
    {
        TDF_Label referred;
        if (XCAFDoc_ShapeTool::IsReference(label)
            && XCAFDoc_ShapeTool::GetReferredShape(label, referred)) {
            Handle(TDataStd_Name) own;
            bool hasName = label.FindAttribute(TDataStd_Name::GetID(), own);
            return visit(referred, location * XCAFDoc_ShapeTool::GetLocation(label),
                         hasName ? &label : named);
        }
        const TDF_Label& nameLabel = named ? *named : label;
        Handle(IGESData_IGESEntity) entity;
        if (XCAFDoc_ShapeTool::IsAssembly(label)) {
            TDF_LabelSequence children;
            XCAFDoc_ShapeTool::GetComponents(label, children);
            std::vector<Handle(IGESData_IGESEntity)> members;
            for (int i = 1; i <= children.Length(); ++i) {
                Handle(IGESData_IGESEntity) child = visit(children.Value(i), location, nullptr);
                if (!child.IsNull()) {
                    members.push_back(child);
                }
            }
            if (!members.empty()) {
                entity = group(members);
            }
        }
        else {
            entity = body(XCAFDoc_ShapeTool::GetShape(label).Moved(location));
        }
        name(entity, nameLabel, writer.Model());
        return entity;
    }

    IGESCAFControl_Writer& writer;
    Handle(IGESData_IGESEntity) top;
    std::vector<std::pair<TopoDS_Shape, Handle(IGESData_IGESEntity)>> solids;
    std::map<const Standard_Transient*, Handle(IGESBasic_Group)> parents;
};
}  // namespace

WriterIges::WriterIges(const Base::FileInfo& file)  // NOLINT
    : file {file}
{}

void WriterIges::write(Handle(TDocStd_Document) hDoc) const  // NOLINT
{
    std::string utf8Name = file.filePath();
    std::string name8bit = Part::encodeFilename(utf8Name);

    IGESControl_Controller::Init();
    IGESCAFControl_Writer writer;
    IGESData_GlobalSection header = writer.Model()->GlobalSection();
    header.SetAuthorName(new TCollection_HAsciiString(Part::Interface::writeIgesHeaderAuthor()));
    header.SetCompanyName(new TCollection_HAsciiString(Part::Interface::writeIgesHeaderCompany()));
    header.SetSendName(new TCollection_HAsciiString(Part::Interface::writeIgesHeaderProduct()));
    writer.Model()->SetGlobalSection(header);
    writer.Transfer(hDoc);
    if (writer.GetNameMode()) {
        TDF_LabelSequence roots;
        XCAFDoc_DocumentTool::ShapeTool(hDoc->Main())->GetFreeShapes(roots);
        for (int i = 1; i <= roots.Length(); ++i) {
            if (XCAFDoc_ShapeTool::IsAssembly(roots.Value(i))) {
                nameSubShapes(writer, roots.Value(i), TopLoc_Location());
                IgesTree(writer).root(roots.Value(i));
            }
        }
    }
    Standard_Boolean ret = writer.Write(name8bit.c_str());
    if (!ret) {
        throw Base::FileException("Cannot open file: ", file);
    }
}
