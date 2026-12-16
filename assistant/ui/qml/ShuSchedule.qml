import QtQuick
import QtQuick.Controls.Basic
import "." as Ui

Rectangle {
    id: card
    objectName: "shu-card"
    property var info: Shu.state
    readonly property bool reviewing: info.count > 0
    onInfoChanged: {
        if (!info.login) {
            user.clear(); password.clear(); code.clear(); remember.checked = false
        } else if (info.methods.length > 0) {
            user.clear()
        }
    }
    onReviewingChanged: {
        monday.clear()
        weeks.text = String(info.weeks)
    }
    height: content.height + 28
    color: Ui.Theme.card
    radius: Ui.Theme.radiusLg

    component Caption: Text {
        font.family: Ui.Theme.fontFamily
        font.pixelSize: Ui.Theme.fsSub
        color: Ui.Theme.fg2
        textFormat: Text.PlainText
    }
    component Action: Button {
        id: btn
        property bool primary: false
        implicitWidth: implicitContentWidth + 24
        implicitHeight: 30
        opacity: enabled ? 1 : 0.55
        contentItem: Caption {
            text: btn.text
            color: btn.primary ? "white" : Ui.Theme.fg
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            color: btn.primary ? (btn.down ? Ui.Theme.primaryDeep : Ui.Theme.primary)
                               : (btn.down ? Ui.Theme.well : Ui.Theme.track)
            radius: 15
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
    }
    component Field: TextField {
        id: field
        height: 32
        font.family: Ui.Theme.fontFamily
        font.pixelSize: Ui.Theme.fsBody
        color: Ui.Theme.fg
        placeholderTextColor: Ui.Theme.fg2
        leftPadding: 10
        selectByMouse: true
        background: Rectangle {
            radius: 16; color: Ui.Theme.track
            border.color: Ui.Theme.primary; border.width: field.activeFocus ? 2 : 0
        }
    }

    Column {
        id: content
        x: 14; y: 14; width: parent.width - 28; spacing: 9
        Item {
            width: parent.width; height: 20
            Caption {
                text: "上海大学教务"; color: Ui.Theme.fg
                font.pixelSize: Ui.Theme.fsTitle; font.weight: Font.DemiBold
                anchors.verticalCenter: parent.verticalCenter
            }
            Caption {
                objectName: "shu-source"
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                text: info.active ? "当前使用教务课表" : "当前使用学习通"
                color: info.active ? Ui.Theme.ok : Ui.Theme.fg2
            }
        }
        Caption {
            width: parent.width; wrapMode: Text.Wrap
            objectName: "shu-network-guide"
            text: "校外先连接学校 aTrust VPN，校内网可直连。学年和学期代码留空时，课表和考试各用教务页面的默认学期。常见学期代码为 3 / 12 / 16。"
        }
        Flow {
            visible: !card.reviewing && !info.login
            width: parent.width; spacing: 8
            Field { id: year; width: 124; maximumLength: 4; placeholderText: "学年起始年"; enabled: !info.busy }
            Field { id: term; width: 112; maximumLength: 2; placeholderText: "教务学期代码"; enabled: !info.busy }
        }
        Flow {
            visible: !card.reviewing && !info.login
            width: parent.width; spacing: 8
            Action {
                objectName: "shu-sync"; enabled: !info.busy; primary: true
                text: info.busy ? "正在处理…" : "同步课表和考试"
                onClicked: Shu.sync(year.text, term.text, false)
            }
            Action {
                enabled: !info.busy; text: "只同步考试"
                onClicked: Shu.sync(year.text, term.text, true)
            }
            Action {
                objectName: "shu-file"
                enabled: !info.busy; text: "导入文件"
                onClicked: Shu.chooseFile()
            }
        }
        Column {
            visible: info.login
            width: parent.width; spacing: 8
            Caption { text: "上大统一身份认证"; color: Ui.Theme.fg }
            Flow {
                visible: info.methods.length === 0
                width: parent.width; spacing: 8
                Field {
                    id: user; objectName: "shu-user"; width: 136; placeholderText: "学号 / 工号"
                    inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                    enabled: !info.busy
                }
                Field {
                    id: password; objectName: "shu-password"; width: 148; placeholderText: "统一认证密码"
                    echoMode: TextInput.Password; enabled: !info.busy
                }
            }
            CheckBox {
                id: remember; visible: info.methods.length === 0
                text: "在这台电脑上加密保留登录会话"; enabled: !info.busy
            }
            Flow {
                width: parent.width; spacing: 8
                Action {
                    objectName: "shu-login"; visible: info.methods.length === 0; primary: true
                    text: "登录"; enabled: !info.busy && user.text !== "" && password.text !== ""
                    onClicked: {
                        Shu.login(user.text, password.text, remember.checked)
                        password.clear()
                    }
                }
                Action {
                    objectName: "shu-send-wecom"; visible: info.methods.indexOf("wecom") >= 0
                    text: "发企业微信验证码"; enabled: !info.busy
                    onClicked: Shu.sendCode("wecom")
                }
                Action {
                    objectName: "shu-send-sms"; visible: info.methods.indexOf("sms") >= 0
                    text: "发短信验证码"; enabled: !info.busy
                    onClicked: Shu.sendCode("sms")
                }
                Action {
                    text: "取消登录"; enabled: !info.busy
                    onClicked: {
                        Shu.cancel()
                        user.clear(); password.clear(); code.clear(); remember.checked = false
                    }
                }
            }
            Flow {
                visible: info.sent
                width: parent.width; spacing: 8
                Field {
                    id: code; objectName: "shu-code"; width: 120; maximumLength: 8
                    inputMethodHints: Qt.ImhDigitsOnly | Qt.ImhSensitiveData
                    echoMode: TextInput.Password; placeholderText: "收到的验证码"; enabled: !info.busy
                }
                Action {
                    objectName: "shu-verify"; text: "验证"; enabled: !info.busy; primary: true
                    onClicked: { Shu.verify(code.text); code.clear() }
                }
            }
        }
        Flow {
            visible: !card.reviewing && !info.login
            width: parent.width; spacing: 8
            Action {
                enabled: !info.busy; text: clearTimer.running ? "确认清除会话" : "清除会话"
                onClicked: {
                    if (clearTimer.running) {
                        clearTimer.stop()
                        Shu.clearSession()
                        user.clear(); password.clear(); code.clear(); remember.checked = false
                    } else clearTimer.start()
                }
                Timer { id: clearTimer; interval: 3500 }
            }
            Action { objectName: "shu-atrust"; text: "学校 aTrust"; onClicked: Qt.openUrlExternally("https://atrust.shu.edu.cn/") }
        }
        Column {
            visible: card.reviewing
            width: parent.width; spacing: 8
            Caption {
                width: parent.width; elide: Text.ElideRight; color: Ui.Theme.fg
                text: "共 " + info.count + " 门课  ·  " + info.preview + (info.count > 3 ? "…" : "")
            }
            Caption {
                width: parent.width; wrapMode: Text.Wrap
                text: "请核对选课学期。仅在以下教学周内使用这张课表，首周日期相同会替换原课表。"
            }
            Row {
                spacing: 8
                Caption { text: "首周周一"; topPadding: 8 }
                Field {
                    id: monday; objectName: "shu-monday"
                    width: 126; placeholderText: "YYYY-MM-DD"; maximumLength: 10
                }
                Caption { text: "学期周数"; topPadding: 8 }
                Field {
                    id: weeks; objectName: "shu-weeks"
                    width: 54; maximumLength: 2
                    validator: IntValidator { bottom: 1; top: 52 }
                }
            }
            Row {
                spacing: 8
                Action {
                    objectName: "shu-confirm"; enabled: !info.busy; primary: true; text: "确认导入"
                    onClicked: Shu.confirm(monday.text, Number(weeks.text))
                }
                Action { text: "取消"; enabled: !info.busy; onClicked: Shu.cancel() }
                Action { text: "查看校历"; onClicked: Qt.openUrlExternally("https://bksy.shu.edu.cn/jxxl/jnxl.htm") }
            }
        }
        Caption {
            objectName: "shu-error"
            width: parent.width; wrapMode: Text.Wrap; color: Ui.Theme.warn
            visible: info.error !== ""; text: info.error
        }
        Caption {
            width: parent.width; wrapMode: Text.Wrap; color: Ui.Theme.ok
            visible: info.message !== ""; text: info.message
        }
        Repeater {
            model: info.terms
            delegate: Item {
                required property var modelData
                width: content.width; height: 40
                Column {
                    width: parent.width - 100
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2
                    Caption {
                        width: parent.width; elide: Text.ElideRight
                        color: modelData.active ? Ui.Theme.primary : Ui.Theme.fg
                        text: modelData.first + " 至 " + modelData.last + (modelData.active ? "  ·  使用中" : "")
                    }
                    Caption { text: "导入于 " + modelData.saved_at.slice(0, 16).replace("T", " ") }
                }
                Action {
                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                    objectName: "shu-remove-" + modelData.first
                    enabled: !card.reviewing && !info.busy
                    text: reset.running ? "确认清除" : "清除此学期"
                    onClicked: {
                        if (reset.running) Shu.remove(modelData.first)
                        else reset.start()
                    }
                    Timer { id: reset; interval: 3500 }
                }
            }
        }
    }
}
