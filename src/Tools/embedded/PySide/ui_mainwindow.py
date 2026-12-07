# SPDX-License-Identifier: LGPL-2.1-or-later

# Form implementation generated from reading ui file 'mainwindow.ui'
#
# Created: Fri Nov 20 18:03:04 2015
#      by: pyside-uic 0.2.13 running on PySide 1.1.0
#
# WARNING! All changes made in this file will be lost!

from PySide import QtCore, QtGui


class Ui_MainWindow(object):
    def setupUi(self, MainWindow):
        MainWindow.setObjectName("MainWindow")
        MainWindow.resize(800, 600)
        self.centralwidget = QtGui.QWidget(MainWindow)
        self.centralwidget.setObjectName("centralwidget")
        MainWindow.setCentralWidget(self.centralwidget)
        self.menubar = QtGui.QMenuBar(MainWindow)
        self.menubar.setGeometry(QtCore.QRect(0, 0, 800, 25))
        self.menubar.setObjectName("menubar")
        self.menuFoamCAD = QtGui.QMenu(self.menubar)
        self.menuFoamCAD.setObjectName("menuFoamCAD")
        MainWindow.setMenuBar(self.menubar)
        self.statusbar = QtGui.QStatusBar(MainWindow)
        self.statusbar.setObjectName("statusbar")
        MainWindow.setStatusBar(self.statusbar)
        self.actionEmbed = QtGui.QAction(MainWindow)
        self.actionEmbed.setObjectName("actionEmbed")
        self.actionDocument = QtGui.QAction(MainWindow)
        self.actionDocument.setObjectName("actionDocument")
        self.actionCube = QtGui.QAction(MainWindow)
        self.actionCube.setObjectName("actionCube")
        self.menuFoamCAD.addAction(self.actionEmbed)
        self.menuFoamCAD.addAction(self.actionDocument)
        self.menuFoamCAD.addAction(self.actionCube)
        self.menubar.addAction(self.menuFoamCAD.menuAction())

        self.retranslateUi(MainWindow)
        QtCore.QMetaObject.connectSlotsByName(MainWindow)

    def retranslateUi(self, MainWindow):
        MainWindow.setWindowTitle(
            QtGui.QApplication.translate(
                "MainWindow", "MainWindow", None, QtGui.QApplication.UnicodeUTF8
            )
        )
        self.menuFoamCAD.setTitle(
            QtGui.QApplication.translate(
                "MainWindow", "FoamCAD", None, QtGui.QApplication.UnicodeUTF8
            )
        )
        self.actionEmbed.setText(
            QtGui.QApplication.translate(
                "MainWindow", "Embed", None, QtGui.QApplication.UnicodeUTF8
            )
        )
        self.actionDocument.setText(
            QtGui.QApplication.translate(
                "MainWindow", "Document", None, QtGui.QApplication.UnicodeUTF8
            )
        )
        self.actionCube.setText(
            QtGui.QApplication.translate("MainWindow", "Cube", None, QtGui.QApplication.UnicodeUTF8)
        )
