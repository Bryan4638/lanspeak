"""Botón «ir al final» de los chats: aparece al subir por la conversación y vuelve al último mensaje."""

from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtWidgets import QApplication

COMPONENTS = Path(__file__).resolve().parent.parent / "app" / "ui" / "qml" / "components"


def test_jump_to_end_button():
    app = QApplication.instance() or QApplication([])
    engine = QQmlApplicationEngine()
    engine.loadData(f'''import QtQuick
import QtQuick.Window
import "{QUrl.fromLocalFile(str(COMPONENTS)).toString()}"
Window {{
    width: 320; height: 300; visible: true
    ListView {{
        id: list
        objectName: "list"
        anchors.fill: parent
        model: 60
        delegate: Item {{ width: 320; height: 30 + (index % 3) * 12 }}
        Component.onCompleted: positionViewAtEnd()
        JumpToEnd {{ objectName: "jump"; view: list; anchors.right: parent.right; anchors.bottom: parent.bottom }}
    }}
}}'''.encode(), QUrl())
    assert engine.rootObjects(), "no cargó"
    win = engine.rootObjects()[0]
    view, jump = win.findChild(QQuickItem, "list"), win.findChild(QQuickItem, "jump")

    def settle():
        for _ in range(20):
            app.processEvents()

    settle()
    assert view.property("atYEnd") and not jump.property("shown")       # al final: no hace falta
    QMetaObject.invokeMethod(view, "positionViewAtBeginning")
    settle()
    assert jump.property("shown") and jump.property("away") > 1000      # se subió: aparece
    QMetaObject.invokeMethod(jump, "clicked")
    settle()
    assert view.property("atYEnd") and not jump.property("shown")       # vuelve al último mensaje

    # una conversación que cabe entera, o vacía, nunca lo muestra
    view.setProperty("model", 3)
    settle()
    assert not jump.property("shown")
    view.setProperty("model", 0)
    settle()
    assert not jump.property("shown")
    win.close()
    engine.deleteLater()
