pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Shapes
import "." as Ui

// 窗口仅覆盖组件，壁纸仍由系统绘制。透明度只作用于底色，文字始终清晰。
Window {
    id: root
    title: "Assist · 桌面组件"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnBottomHint
           | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint
    color: "transparent"
    required property var view
    required property var widgetBridge
    required property var detailBridge
    property int zoom: 100
    property bool folded: false
    property bool privateMode: false
    property bool autoPlace: true
    property int shade: -1  // -1 跟随静态壁纸，0–100 为手动不透明度
    property int autoShade: 32
    property bool tuning: false
    readonly property int strength: shade < 0 ? autoShade : shade
    readonly property bool controls: hover.hovered || tuning || folded
    readonly property int listLimit: 260
    property bool urgentOnly: false
    property string expandedKey: ""
    onUrgentOnlyChanged: expandedKey = ""
    readonly property int panelWidth: 388
    readonly property int panelHeight: 580
    readonly property bool busy: widgetBridge.scanning || detailBridge.refreshing
    readonly property color peach: "#FFBAA1"
    readonly property color muted: "#E3D9DC"
    readonly property color amber: "#FFD4A3"
    readonly property color ink: "#FFFAF6"
    readonly property color line: "#34FFF4ED"
    signal layoutEdited()
    signal refitRequested()

    width: Math.round(panelWidth * zoom / 100)
    height: Math.round(card.height * zoom / 100)

    component Copy: Text {
        textFormat: Text.PlainText
        font.family: Ui.Theme.fontFamily; font.pixelSize: 12
        color: root.ink
        elide: Text.ElideRight
    }
    component LineIcon: Shape {
        id: icon
        property string path
        property color tint: root.peach
        width: 24; height: 24
        ShapePath {
            strokeColor: icon.tint; strokeWidth: 1.7; fillColor: "transparent"
            capStyle: ShapePath.RoundCap; joinStyle: ShapePath.RoundJoin
            PathSvg { path: icon.path }
        }
    }
    component Action: Button {
        id: action
        property string path: ""
        property bool selected: false
        property color tint: selected ? "#33212B" : hovered ? root.ink : root.muted
        width: 32; height: 32; padding: 0
        hoverEnabled: true
        background: Rectangle {
            radius: height / 2
            color: action.selected ? root.peach : action.hovered ? "#21FFFFFF" : "transparent"
        }
        contentItem: Item {
            LineIcon {
                anchors.centerIn: parent; visible: !!action.path
                path: action.path; tint: action.tint; scale: 0.82
            }
            Copy {
                anchors.centerIn: parent; visible: !action.path
                text: action.text; color: action.tint; font.weight: Font.Medium
            }
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        ToolTip.visible: root.folded && hovered && !!path
        ToolTip.delay: 500; ToolTip.text: text
    }

    Item {
        id: card
        width: root.panelWidth
        height: root.folded ? 68 : root.privateMode ? 276 : root.panelHeight - root.listLimit + tasks.height
        scale: root.zoom / 100; transformOrigin: Item.TopLeft
        HoverHandler { id: hover }
        Rectangle {
            id: veil
            objectName: "desktop-veil"
            anchors.fill: parent; radius: root.folded ? 22 : 18
            // 在深色天空上淡出钟面底色。Windows 逐像素命中测试需要非零 alpha。
            readonly property real body: Math.max(1 / 255, root.strength / 100)
            readonly property real headerAlpha: root.folded || root.shade >= 0 ? body
                                        : Math.max(1 / 255, (root.strength - 36) / 56)
            gradient: Gradient {
                GradientStop { position: 0; color: Qt.rgba(0.08, 0.08, 0.12, veil.headerAlpha) }
                GradientStop { position: Math.min(1, 105 / veil.height); color: Qt.rgba(0.09, 0.08, 0.12, veil.body) }
                GradientStop { position: 1; color: Qt.rgba(0.13, 0.08, 0.12, veil.body) }
            }
        }

        MouseArea {
            objectName: "desktop-drag"
            width: 230; height: root.folded ? 68 : 100
            cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
            property point anchor
            property point origin
            onPressed: mouse => {
                anchor = mapToGlobal(mouse.x, mouse.y)
                origin = Qt.point(root.x, root.y)
            }
            onPositionChanged: mouse => {
                if (!pressed) return
                const point = mapToGlobal(mouse.x, mouse.y)
                root.x = origin.x + point.x - anchor.x
                root.y = origin.y + point.y - anchor.y
            }
            onReleased: if (origin.x !== root.x || origin.y !== root.y) {
                root.autoPlace = false
                root.layoutEdited()
            }
        }
        Copy {
            x: 17; y: 0; height: root.folded ? 65 : 94; verticalAlignment: Text.AlignVCenter
            font.family: "Segoe UI"; font.pixelSize: root.folded ? 34 : 72; font.weight: Font.Light
            font.letterSpacing: root.folded ? 0 : -2
            font.features: ({ "tnum": 1 })
            text: root.view.clock
        }
        Row {
            anchors.right: parent.right; anchors.rightMargin: 17; y: 28; spacing: 8
            visible: !root.controls
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                width: 7; height: 7; rotation: 45; color: root.peach
            }
            Copy {
                text: "ASSIST"; font.family: "Segoe UI"; font.weight: Font.DemiBold
                font.pixelSize: 12; font.letterSpacing: 4; color: root.peach
            }
        }
        Copy {
            x: root.folded ? 117 : 212; y: root.folded ? 24 : 54
            width: root.folded ? 110 : 156
            horizontalAlignment: root.folded ? Text.AlignLeft : Text.AlignRight
            readonly property string hint: look.hovered ? look.text : privacy.hovered ? privacy.text
                                             : settings.hovered ? settings.text : fold.hovered ? fold.text : ""
            font.pixelSize: root.folded || hint ? 12 : 15
            font.letterSpacing: root.folded || hint ? 0 : 1
            text: !root.folded ? (hint || root.view.date) : !root.view.complete ? root.view.warning
                  : "24 小时内 " + root.view.urgent + " 项"
            color: root.folded && (!root.view.complete || root.view.urgent) ? root.amber : root.ink
        }
        Row {
            x: root.folded ? 264 : 228; y: 18; spacing: 4
            opacity: root.controls ? 1 : 0
            Action {
                id: look
                objectName: "desktop-appearance"; text: "壁纸适配"
                visible: !root.folded; selected: root.tuning
                path: "M12 2 V4 M12 20 V22 M2 12 H4 M20 12 H22 M5 5 L6.5 6.5 M17.5 17.5 L19 19 M5 19 L6.5 17.5 M17.5 6.5 L19 5 M17 12 A5 5 0 1 1 7 12 A5 5 0 1 1 17 12"
                onClicked: root.tuning = !root.tuning
            }
            Action {
                id: privacy
                objectName: "desktop-privacy"
                text: root.privateMode ? "显示课程与待办" : "开启隐私模式"
                selected: root.privateMode
                path: "M2 12 Q12 -3 22 12 Q12 27 2 12 Z M15 12 A3 3 0 1 1 9 12 A3 3 0 1 1 15 12"
                      + (root.privateMode ? " M3 3 L21 21" : "")
                onClicked: {
                    root.tuning = false
                    root.expandedKey = ""
                    root.privateMode = !root.privateMode
                    root.layoutEdited()
                }
            }
            Action {
                id: settings
                objectName: "desktop-settings"; text: "显示设置"
                path: "M3 7 H7 M13 7 H21 M3 17 H12 M18 17 H21 M13 7 A3 3 0 1 1 7 7 A3 3 0 1 1 13 7 M18 17 A3 3 0 1 1 12 17 A3 3 0 1 1 18 17"
                onClicked: { root.tuning = false; root.widgetBridge.action("open_settings") }
            }
            Action {
                id: fold
                objectName: "desktop-fold"; text: root.folded ? "展开面板" : "收起面板"
                path: "M5 12 H19" + (root.folded ? " M12 5 V19" : "")
                onClicked: { root.tuning = false; root.folded = !root.folded; root.layoutEdited() }
            }
        }

        Rectangle {
            visible: root.tuning && !root.folded
            x: 20; y: 102; width: 348; height: 102; radius: 12
            color: "#EC2F272F"
            Copy {
                x: 14; y: 17; font.pixelSize: 13
                text: "底色不透明度  " + root.strength + "%"
            }
            Slider {
                id: shadeSlider
                objectName: "desktop-shade"
                x: 10; y: 48; width: 220; height: 42; padding: 6
                from: 0; to: 100; stepSize: 1; value: root.strength
                background: Rectangle {
                    x: shadeSlider.leftPadding; y: (shadeSlider.height - height) / 2
                    height: 4; radius: 2; width: shadeSlider.availableWidth; color: "#40FFFFFF"
                    Rectangle {
                        height: parent.height; radius: 2; width: parent.width * shadeSlider.visualPosition
                        color: root.peach
                    }
                }
                handle: Rectangle {
                    x: shadeSlider.leftPadding + shadeSlider.visualPosition * (shadeSlider.availableWidth - width)
                    anchors.verticalCenter: parent.verticalCenter
                    width: 14; height: 14; radius: 7; color: root.ink
                }
                onMoved: root.shade = Math.round(value)
                onPressedChanged: if (!pressed) root.layoutEdited()
            }
            Action {
                objectName: "desktop-shade-auto"; x: 146; y: 11; width: 54; height: 30
                text: "自动"; selected: root.shade < 0
                onClicked: { root.shade = -1; root.layoutEdited() }
            }
            Action {
                objectName: "desktop-reset"; x: 240; y: 10; width: 96
                text: "恢复右侧布局"
                onClicked: { root.autoPlace = true; root.layoutEdited() }
            }
            Action {
                objectName: "desktop-done"; x: 249; y: 53; width: 78; selected: true
                text: "完成"; onClicked: root.tuning = false
            }
        }
        Item {
            visible: root.privateMode && !root.folded && !root.tuning
            x: 20; y: 102; width: 348; height: 102
            Rectangle { anchors.fill: parent; radius: 12; color: "#10FFFFFF" }
            Column {
                anchors.centerIn: parent; spacing: 8
                Copy {
                    anchors.horizontalCenter: parent.horizontalCenter
                    font.pixelSize: 24; font.weight: Font.Medium; color: root.peach
                    text: (root.view.complete ? "" : "已读到 ") + root.view.total + " 项待办"
                }
                Copy {
                    anchors.horizontalCenter: parent.horizontalCenter
                    color: root.muted; text: "24 小时内 " + root.view.urgent + " 项    ·    隐私模式已开启"
                }
            }
        }
        Item {
            visible: !root.folded && !root.privateMode
            x: 20; y: 102; width: 348; height: 158 + tasks.height
            Item {
                visible: !root.tuning
                width: parent.width; height: 102
                Rectangle {
                    anchors.fill: parent; radius: 10
                    gradient: Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop { position: 0; color: "#1EFFB199" }
                        GradientStop { position: 1; color: "#04FFB199" }
                    }
                }
                Rectangle { x: 0; y: 15; width: 3; height: 14; radius: 1.5; color: root.peach }
                Copy { x: 16; y: 12; color: root.peach; font.letterSpacing: 1.5; text: root.view.lesson.label || "" }
                Copy {
                    id: lessonTitle
                    x: 15; y: 33; width: 310
                    font.pixelSize: 22; font.weight: Font.DemiBold
                    text: root.view.lesson.name || ""
                }
                Copy {
                    id: lessonDetail
                    x: 16; y: 71; width: 310; color: root.muted; font.pixelSize: 13
                    text: root.view.lesson.detail || ""
                }
                // 长课程名或教室号需要横向空间时让出装饰区。
                Shape {
                    visible: lessonTitle.implicitWidth < 202 && lessonDetail.implicitWidth < 202
                    x: 225; y: 11; width: 116; height: 78
                    ShapePath {
                        strokeColor: "transparent"; fillColor: "#EDFFB399"
                        PathSvg { path: "M54 32 A16 16 0 1 1 85 37 L71 27 L62 34 Z" }
                    }
                    ShapePath {
                        strokeColor: "#9BFFB59D"; strokeWidth: 1.1; fillColor: "transparent"
                        PathSvg { path: "M1 60 H9 L39 32 L55 47 M49 42 L71 30 L110 60 H115 M65 43 L74 49 L78 46 L95 60 M17 60 H86 M31 66 H104 M54 72 H77" }
                    }
                }
            }
            Copy { x: 1; y: 120; text: "待办"; font.pixelSize: 17; font.weight: Font.DemiBold }
            Row {
                x: parent.width - width; y: 119; spacing: 4
                Action {
                    objectName: "desktop-all"; width: 68; height: 26
                    text: (root.view.complete ? "全部 " : "已读 ") + root.view.total; selected: !root.urgentOnly
                    onClicked: root.urgentOnly = false
                }
                Action {
                    objectName: "desktop-urgent"; width: 94; height: 26
                    text: "24 小时内 " + root.view.urgent; selected: root.urgentOnly
                    onClicked: root.urgentOnly = true
                }
            }
            ListView {
                id: tasks
                objectName: "desktop-list"
                y: 158; width: parent.width; clip: true
                height: Math.min(root.listLimit, Math.max(80, contentHeight))
                // 等窗口高度绑定更新后再校正屏幕边界。筛选/心跳不写用户布局。
                onHeightChanged: if (root.visible && visible) Qt.callLater(root.refitRequested)
                boundsBehavior: Flickable.StopAtBounds
                // 心跳刷新剩余时间后仍停在原阅读位置，切换筛选才回到顶部。
                function reload(reset) {
                    const offset = reset ? 0 : contentY - originY
                    model = root.urgentOnly ? root.view.items.filter(r => r.urgent) : root.view.items
                    forceLayout()
                    contentY = originY + Math.max(0, Math.min(offset, contentHeight - height))
                }
                Component.onCompleted: reload(true)
                Connections {
                    target: root
                    function onViewChanged() { tasks.reload(false) }
                    function onUrgentOnlyChanged() { tasks.reload(true) }
                }
                ScrollBar.vertical: ScrollBar {
                    visible: tasks.contentHeight > tasks.height; implicitWidth: 4; padding: 0
                    contentItem: Rectangle { radius: 2; color: "#90FFE1D5" }
                }
                delegate: Rectangle {
                    id: task
                    required property var modelData
                    required property int index
                    readonly property var row: modelData
                    readonly property string key: row.todoId || JSON.stringify([row.kind, row.course, row.title, row.deadlineLabel, index])
                    readonly property bool expanded: root.expandedKey === key
                    readonly property int kind: ["作业", "考试", "活动", "任务点", "待办"].indexOf(row.kind)
                    readonly property color accent: [root.peach, "#E0CCFF", root.amber, "#D5E2FF", Ui.Theme.primary][kind]
                    width: tasks.width; height: expanded ? 73 + full.implicitHeight : 65
                    radius: 10; color: pointer.containsMouse || expanded ? "#12FFFFFF" : "transparent"
                    Rectangle { visible: task.index > 0; width: parent.width; height: 1; color: "#22FFF4ED" }
                    Rectangle {
                        x: 1; y: 16; width: 33; height: 33; radius: 10
                        color: Qt.rgba(task.accent.r, task.accent.g, task.accent.b, 0.11)
                        LineIcon {
                            anchors.centerIn: parent; scale: 0.8; tint: task.accent
                            path: ["M5 3 H14 L19 8 V21 H5 Z M14 3 V8 H19 M9 12 H15 M9 16 H13",
                                   "M2 9 L12 4 L22 9 L12 14 Z M6 11 V17 Q12 21 18 17 V11 M22 9 V16",
                                   "M3 7 L12 3 L21 7 L12 11 Z M3 7 V17 L12 21 L21 17 V7 M12 11 V21",
                                   "M3 6 L5 8 L8 4 M12 6 H21 M3 13 L5 15 L8 11 M12 13 H21 M4 20 H6 M12 20 H21",
                                   "M5 3 H19 V21 H5 Z M8 12 L11 15 L16 9"][task.kind]
                        }
                    }
                    Copy {
                        id: taskTitle
                        x: 46; y: 11; width: remaining.x - x - 8
                        font.pixelSize: 15; font.weight: Font.Medium; text: task.row.title
                    }
                    Copy {
                        x: 46; y: 36; width: 264; color: task.row.stale ? root.amber : root.muted
                        text: (task.row.stale ? "上次同步 · " : "") + (task.row.course ? task.row.course + " · " : "")
                              + (task.row.source || task.row.kind)
                    }
                    Copy {
                        id: remaining
                        x: task.width - width - 8; y: 14; width: Math.min(106, implicitWidth)
                        text: task.row.remainText + (["low", "mid", "high"].includes(task.row.urgency)
                              && task.row.kind !== "任务点" && task.row.deadlineLabel !== "截止未知" ? "后" : "")
                        color: task.row.urgent || task.row.urgency === "expired" ? root.amber : root.muted
                    }
                    LineIcon {
                        x: task.width - 26; y: 31; scale: 0.72; tint: root.muted
                        visible: pointer.containsMouse || task.expanded
                        path: "M7 10 L12 15 L17 10"; rotation: task.expanded ? 180 : 0
                    }
                    Copy {
                        id: full
                        x: 46; y: 60; width: task.width - 68; visible: task.expanded
                        wrapMode: Text.WrapAnywhere; maximumLineCount: 5; lineHeight: 1.3
                        color: root.peach
                        text: (taskTitle.truncated ? task.row.title + "\n" : "")
                              + [task.row.status, task.row.deadlineLabel].filter(Boolean).join("   ·   ")
                    }
                    MouseArea {
                        id: pointer
                        anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            root.expandedKey = task.expanded ? "" : task.key
                            if (task.expanded) {
                                tasks.forceLayout()
                                tasks.positionViewAtIndex(task.index, ListView.Contain)
                            }
                        }
                    }
                }
                Copy {
                    anchors.centerIn: parent; visible: tasks.count === 0; color: root.muted
                    text: !root.view.complete ? "等待完整的待办数据" : root.urgentOnly ? "24 小时内没有待办" : "当前没有待办"
                }
            }
        }

        Item {
            x: 20; y: card.height - height; width: 348; height: 56; visible: !root.folded
            Rectangle { width: parent.width; height: 1; color: root.line }
            Rectangle {
                x: 2; y: 25; width: 6; height: 6; radius: 3
                color: !root.view.complete ? root.amber : root.peach
            }
            Copy {
                x: 15; y: 19; width: 190; color: root.view.complete ? root.muted : root.amber
                text: root.busy ? "正在同步…" : !root.view.complete ? root.view.warning
                      : root.view.lastSync === "—" ? "本地待办" : "上次巡检  " + root.view.lastSync
            }
            Action {
                x: root.privateMode ? 270 : 210; y: 12; width: 54; enabled: !root.busy; objectName: "desktop-refresh"
                text: root.view.complete ? "刷新" : "重试"; opacity: enabled ? 1 : 0.5
                onClicked: root.detailBridge.refreshHw()
            }
            Action {
                x: 267; y: 12; width: 62; objectName: "desktop-board"
                visible: !root.privateMode; text: "详情  ↗"
                onClicked: root.widgetBridge.action("open_detail_hw")
            }
        }
        MouseArea {
            id: grip
            objectName: "desktop-resize"
            anchors.right: parent.right; anchors.bottom: parent.bottom
            width: 32; height: 32; visible: !root.folded
            cursorShape: Qt.SizeFDiagCursor
            property real startX
            property int startZoom
            LineIcon {
                x: 0; y: 0; visible: root.controls
                tint: grip.pressed ? root.peach : root.muted
                path: "M8 20 L20 8 M15 20 L20 15"
            }
            onPressed: mouse => {
                startX = mapToGlobal(mouse.x, mouse.y).x
                startZoom = root.zoom
            }
            onPositionChanged: mouse => {
                if (!pressed) return
                const dx = mapToGlobal(mouse.x, mouse.y).x - startX
                root.zoom = Math.min(140, Math.max(80, Math.round(startZoom + dx * 100 / root.panelWidth)))
            }
            onReleased: {
                if (startZoom !== root.zoom) root.autoPlace = false
                root.layoutEdited()
            }
        }
    }
}
