# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sample add-on: one command and one ribbon tab.

Its own operation, SAMPLE.MAKE_BLOCK, never enters FoamCAD's capability matrix: the command issues one
CAD.PRIMITIVE.CREATE through FoamCAD's facade for the document, so revisions and undo stay FoamCAD's.
"""

import uuid

EXTENSION_ID = "sample.blocks"
VERSION = "0.1.0"
COMMAND = "SampleBlocks_MakeBlock"
LAST_RESULT = [None]


def make_block(document, size_mm=20.0):
    from foamcad.facade import Actor, Command, Quantity, Source
    from Gui.commands import session  # FoamCAD's facade for this document

    facade = session(document)
    side = Quantity(float(size_mm), "mm")
    result = facade.execute(Command(
        command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER, source=Source.GUI,
        expected_revision=facade.head, idempotency_key="sample-" + uuid.uuid4().hex,
        params={"kind": "box", "length": side, "width": side, "height": side, "name": "SampleBlock"}))
    LAST_RESULT[0] = result
    return result


class MakeBlockCommand:
    def GetResources(self):
        return {"Pixmap": "Part_Box", "MenuText": "Sample Block",
                "ToolTip": "Create a 20 mm block through the sample add-on"}

    def IsActive(self):
        import FoamApp
        return FoamApp.ActiveDocument is not None

    def Activated(self):
        import FoamApp
        result = make_block(FoamApp.ActiveDocument)
        report = FoamApp.Console.PrintMessage if result.succeeded else FoamApp.Console.PrintError
        report("[SampleBlocks] SAMPLE.MAKE_BLOCK: %s\n" % (result.message or result.status.value,))


def contribution():
    from foamcad.ribbon import ButtonSpec, Contribution, GroupSpec, TabSpec

    return Contribution(EXTENSION_ID, VERSION, (
        TabSpec("blocks", "Sample Blocks", (
            GroupSpec("Create", (
                ButtonSpec("Block", COMMAND, icon="box", large=True, operation="SAMPLE.MAKE_BLOCK"),
            )),
        )),
    ))


def install():
    import FoamGui
    from foamcad import ribbon

    FoamGui.addCommand(COMMAND, MakeBlockCommand())
    ribbon.register(contribution())
