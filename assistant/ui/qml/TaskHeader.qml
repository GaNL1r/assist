import QtQuick
import QtQuick.Controls.Basic
import "." as Ui

// 小窗和详情窗共用筛选与读取状态，筛选只影响显示，不改变提醒。
Column {
    id: panel
    property bool compact: false
    property int choice: 0
    property bool showSearch: false
    readonly property var board: DBridge.board
    readonly property var labels: ["全部", "作业", "考试", "任务点", "活动", "24h"]
    readonly property var counts: [board.total, board.counts["作业"], board.counts["考试"],
                                   board.counts["任务点"], board.counts["活动"], board.urgent]
    readonly property var results: {
        const query = search.text.trim().toLowerCase()
        return board.items.filter(r => {
            if (choice === 5 && !r.urgent) return false
            if (choice > 0 && choice < 5 && r.kind !== labels[choice]) return false
            return !query || (r.course + " " + r.title).toLowerCase().includes(query)
        })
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
            maximumLineCount: note.expanded ? 999 : 3; elide: Text.ElideRight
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
            text: enabled ? "刷新重试" : "读取中…"
            background: Rectangle { radius: 8; color: Ui.Theme.card }
            contentItem: Text {
                text: retry.text; color: Ui.Theme.primaryDeep
                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                font.family: Ui.Theme.fontFamily; font.pixelSize: Ui.Theme.fsSub
            }
            onClicked: DBridge.refreshHw()
        }
    }
    Row {
        width: parent.width; spacing: 4
        Repeater {
            model: panel.labels
            delegate: Rectangle {
                required property int index
                required property string modelData
                width: (panel.width - 20) / 6; height: 27; radius: Ui.Theme.radiusSm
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
}
