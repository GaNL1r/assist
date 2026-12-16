import QtQuick
import QtQuick.Controls.Basic
import "." as Ui

Row {
    id: actions
    required property string todoId
    property bool done: false
    spacing: 4

    ActionButton {
        objectName: "todo-toggle-" + actions.todoId
        text: actions.done ? "重新待办" : "✓ 完成"
        onClicked: DBridge.setTodoDone(actions.todoId, !actions.done)
    }
    ActionButton {
        objectName: "todo-delete-" + actions.todoId
        text: "删除"
        ink: Ui.Theme.danger
        onClicked: DBridge.deleteTodo(actions.todoId)
    }

    component ActionButton: Button {
        id: button
        property color ink: Ui.Theme.primaryDeep
        implicitWidth: label.implicitWidth + 12
        implicitHeight: 24
        background: Rectangle {
            radius: 7; color: button.hovered || button.visualFocus ? Ui.Theme.track : Ui.Theme.page
        }
        contentItem: Text {
            id: label
            text: button.text; color: button.ink
            font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsCap
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        }
    }
}
