import QtQuick
import QtQuick.Controls.Basic
import "." as Ui

// 小窗和详情窗共用筛选与读取状态，筛选只影响显示，不改变提醒。
Column {
    id: panel
    property bool compact: false
    property int choice: 0
    property bool creating: false
    property bool showCompleted: false
    property bool showSearch: false
    property string inputError: ""
    readonly property var board: DBridge.board
    readonly property bool needsVerify: board.issues.some(problem => problem.source === "9010")
    readonly property var labels: ["全部", "作业", "考试", "任务点", "活动", "手动", "24h"]
    readonly property var counts: [board.total, board.counts["作业"], board.counts["考试"],
                                   board.counts["任务点"], board.counts["活动"], board.counts["待办"] || 0, board.urgent]
    readonly property var results: {
        const query = search.text.trim().toLowerCase()
        return board.items.filter(r => {
            if (choice === 6 && !r.urgent) return false
            if (choice === 5 && r.kind !== "待办") return false
            if (choice > 0 && choice < 5 && r.kind !== labels[choice]) return false
            return !query || (r.course + " " + r.title).toLowerCase().includes(query)
        })
    }
    function submitTodo() {
        inputError = DBridge.addTodo(todoTitle.text, todoCourse.text, todoDeadline.text)
        if (inputError) return
        todoTitle.clear()
        todoCourse.clear()
        todoDeadline.clear()
        search.clear()
        choice = 0
        creating = false
    }
    spacing: 8
    Item {
        width: panel.width; height: 25
        Text {
            anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
            text: "待办汇总  ·  " + (panel.board.complete ? "" : "已读到 ") + panel.board.total + " 项"
            font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsTitle
            font.weight: Font.DemiBold; color: Ui.Theme.fg
        }
        Text {
            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            text: panel.board.urgent + " 项在 24 小时内"
            font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
            color: panel.board.urgent > 0 ? Ui.Theme.warn : Ui.Theme.fg2
        }
    }
    Flow {
        width: panel.width; spacing: 6
        TaskButton {
            objectName: "todo-new"
            primary: true
            text: panel.creating ? "收起表单" : "+ 新建待办"
            onClicked: {
                panel.creating = !panel.creating
                panel.inputError = ""
                if (panel.creating) todoTitle.forceActiveFocus()
            }
        }
        TaskButton {
            objectName: "hide-expired-homework"
            visible: (panel.board.expiredHomework || 0) > 0
            text: "隐藏已过期作业"
            onClicked: DBridge.hideExpiredHomework()
        }
        TaskButton {
            visible: panel.compact
            text: panel.showSearch ? "收起搜索" : "搜索"
            onClicked: {
                panel.showSearch = !panel.showSearch
                if (panel.showSearch) search.forceActiveFocus()
                else search.clear()
            }
        }
    }
    Rectangle {
        objectName: "todo-form"
        visible: panel.creating
        width: panel.width; height: form.height + 16
        radius: Ui.Theme.radiusMd; color: Ui.Theme.card
        Column {
            id: form
            x: 8; y: 8; width: parent.width - 16; spacing: 6
            TodoField {
                id: todoTitle
                objectName: "todo-title"
                width: form.width; maximumLength: 120
                placeholderText: "标题（必填）"
            }
            Row {
                width: form.width; spacing: 6
                TodoField {
                    id: todoDeadline
                    objectName: "todo-deadline"
                    width: Math.floor((form.width - 6) * 0.59); maximumLength: 24
                    placeholderText: "截止时间（选填）"
                }
                TodoField {
                    id: todoCourse
                    objectName: "todo-course"
                    width: form.width - todoDeadline.width - 6; maximumLength: 40
                    placeholderText: "课程 / 标签（选填）"
                }
            }
            Text {
                width: form.width
                text: panel.inputError || "时间例：2026-12-20 23:59，或只填日期"
                textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
                color: panel.inputError ? Ui.Theme.danger : Ui.Theme.fg2
                font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsCap
                objectName: "todo-form-hint"
            }
            TaskButton {
                objectName: "todo-save"
                text: "添加待办"; primary: true
                onClicked: panel.submitTodo()
            }
        }
    }
    Text {
        visible: DBridge.taskMessage.length > 0
        width: panel.width
        text: DBridge.taskMessage; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere
        color: Ui.Theme.danger; font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
    }
    Rectangle {
        id: note
        property bool expanded: false
        width: panel.width; radius: Ui.Theme.radiusMd
        visible: !panel.board.complete
        height: Math.max(44, reason.implicitHeight + 20)
        color: Ui.Theme.warnSoft
        Text {
            id: reason
            anchors.left: parent.left; anchors.leftMargin: 10
            anchors.right: retry.left; anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText
            maximumLineCount: note.expanded || panel.needsVerify ? 999 : 3; elide: Text.ElideRight
            text: panel.board.warning
            color: Ui.Theme.warn; font.pixelSize: Ui.Theme.fsSub; font.family: Ui.Theme.fontFamily
            MouseArea {
                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                onClicked: note.expanded = !note.expanded
            }
        }
        Button {
            id: retry
            anchors.right: parent.right; anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            width: 62; height: 28; enabled: !DBridge.refreshing && !Bridge.scanning
            text: !enabled ? "读取中…" : panel.needsVerify ? "去验证" : "刷新重试"
            background: Rectangle { radius: 8; color: Ui.Theme.card }
            contentItem: Text {
                text: retry.text; color: Ui.Theme.primaryDeep
                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
            }
            onClicked: {
                if (panel.needsVerify) Bridge.action("open_settings")
                else DBridge.refreshHw()
            }
        }
    }
    Row {
        width: parent.width; spacing: 4
        Repeater {
            model: panel.labels
            delegate: Rectangle {
                required property int index
                required property string modelData
                width: (panel.width - 24) / 7; height: 27; radius: Ui.Theme.radiusSm
                color: panel.choice === index ? Ui.Theme.primary : Ui.Theme.card
                Text {
                    anchors.fill: parent
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    text: modelData + " " + panel.counts[index]
                    fontSizeMode: Text.HorizontalFit; minimumPixelSize: 9
                    color: panel.choice === index ? "white" : Ui.Theme.fg2
                    font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
                }
                MouseArea {
                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                    onClicked: panel.choice = index
                }
            }
        }
    }
    TextField {
        id: search
        width: panel.width; height: 32; visible: !panel.compact || panel.showSearch
        placeholderText: "搜索课程或待办名称"; leftPadding: 10
        font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsBody
        color: Ui.Theme.fg; placeholderTextColor: Ui.Theme.fg3
        background: Rectangle {
            radius: Ui.Theme.radiusMd; color: Ui.Theme.card
            border.color: search.activeFocus ? Ui.Theme.primaryBorder : "transparent"
        }
    }
    TaskButton {
        readonly property int completedCount: (panel.board.completedTodos || []).length
        objectName: "todo-completed"
        visible: completedCount > 0
        text: (panel.showCompleted ? "收起已完成" : "已完成") + " · " + completedCount + " 项"
        onClicked: panel.showCompleted = !panel.showCompleted
    }
    Repeater {
        model: panel.showCompleted ? panel.board.completedTodos || [] : []
        delegate: Rectangle {
            required property var modelData
            width: panel.width; height: 35
            radius: Ui.Theme.radiusSm; color: Ui.Theme.card
            Text {
                x: 8; anchors.verticalCenter: parent.verticalCenter
                width: completedActions.x - x - 6
                text: modelData.title; textFormat: Text.PlainText; elide: Text.ElideRight
                color: Ui.Theme.fg2; font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
            }
            TodoActions {
                id: completedActions
                anchors.right: parent.right; anchors.rightMargin: 6
                anchors.verticalCenter: parent.verticalCenter
                todoId: modelData.id; done: true
            }
        }
    }
    Text {
        visible: panel.results.length === 0 && panel.board.total > 0
        width: parent.width; height: 32; horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter; color: Ui.Theme.fg2
        font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsBody
        text: "当前筛选下没有匹配项"
    }

    component TaskButton: Button {
        id: button
        property bool primary: false
        implicitWidth: buttonLabel.implicitWidth + 18; implicitHeight: 27
        background: Rectangle {
            radius: Ui.Theme.radiusSm
            color: button.primary ? Ui.Theme.primaryDeep
                                  : button.hovered || button.visualFocus ? Ui.Theme.track : Ui.Theme.card
        }
        contentItem: Text {
            id: buttonLabel
            text: button.text; color: button.primary ? "white" : Ui.Theme.fg2
            font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
        }
    }
    component TodoField: TextField {
        id: field
        height: 29; leftPadding: 8; rightPadding: 6; selectByMouse: true
        font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
        color: Ui.Theme.fg; placeholderTextColor: Ui.Theme.fg2
        background: Rectangle {
            radius: Ui.Theme.radiusSm; color: Ui.Theme.track
            border.color: field.activeFocus ? Ui.Theme.primaryBorder : "transparent"
        }
        onAccepted: panel.submitTodo()
    }
}
