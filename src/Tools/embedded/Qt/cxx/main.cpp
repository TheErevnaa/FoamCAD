// SPDX-License-Identifier: LGPL-2.1-or-later

#include <QApplication>
#include <QDialog>
#include <QFileDialog>
#include <QLibrary>
#include <QPushButton>

QLibrary* foamcadPlugin = nullptr;

void loadFoamCAD()
{
    if (!foamcadPlugin) {
        foamcadPlugin = new QLibrary("FoamCADPlugin", qApp);
    }

    if (!foamcadPlugin->isLoaded()) {
        if (foamcadPlugin->load()) {
            QFunctionPointer ptr = foamcadPlugin->resolve("FoamCAD_init");
            if (ptr) {
                ptr();
            }
        }
    }

    // Load a test file
    if (foamcadPlugin->isLoaded()) {
        typedef void (*TestFunction)(const char*);
        TestFunction test = (TestFunction)foamcadPlugin->resolve("FoamCAD_test");
        if (test) {
            QString file = QFileDialog::getOpenFileName();
            if (!file.isEmpty()) {
                test(file.toUtf8());
            }
        }
    }
}

int main(int argc, char** argv)
{
    QApplication app(argc, argv);
    QDialog dlg;
    QPushButton* button = new QPushButton(&dlg);
    button->setGeometry(QRect(140, 110, 90, 23));
    button->setText("Load FoamCAD");
    QObject::connect(button, &QPushButton::clicked, &loadFoamCAD);
    dlg.show();
    return app.exec();
}
