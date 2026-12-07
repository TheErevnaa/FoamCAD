# SPDX-License-Identifier: LGPL-2.1-or-later

# FoamCAD tools of the _TEMPLATEPY_ workbench
# (c) 2001 Juergen Riegel
# License LGPL

import FoamApp, FoamGui


class CmdHelloWorld:
    def Activated(self):
        FoamApp.Console.PrintMessage("Hello, World!\n")

    def IsActive(self):
        return True

    def GetResources(self):
        return {
            "Pixmap": "freecad",
            "MenuText": "Hello World",
            "ToolTip": "Print Hello World",
        }


FoamGui.addCommand("_TEMPLATEPY__HelloWorld", CmdHelloWorld())
