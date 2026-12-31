import QtQuick
import QtQuick.Controls.Basic
import "." as Ui

Rectangle {
    id: card
    objectName: "learning-account-card"
    readonly property var info: LearningAccount.state
    property bool formOpen: false

    function closeForm() {
        formOpen = false
        phone.clear()
        password.clear()
        remember.checked = false
    }
    function submit() {
        if (info.busy || !phone.text.trim() || !password.text)
            return
        const entered = password.text
        password.clear()
        LearningAccount.login(phone.text, entered, remember.checked)
    }
    Connections {
        target: LearningAccount
        function onSignedIn() { card.closeForm() }
        function onChanged() { if (!card.info.captcha) code.clear() }
    }
    onVisibleChanged: {
        if (!visible) {
            closeForm()
            code.clear()
            LearningAccount.close_captcha()
            confirmExit.stop()
        }
    }
    function verifyCode() {
        if (info.busy || captcha.status !== Image.Ready || !code.acceptableInput) return
        const entered = code.text
        code.clear()
        LearningAccount.verify(entered)
    }
    height: content.implicitHeight + 28
    color: Ui.Theme.card
    radius: Ui.Theme.radiusLg

    Timer { id: confirmExit; interval: 3500 }

    component Caption: Text {
        font.family: Ui.Theme.fontFamily
        font.pixelSize: Ui.Theme.fsSub
        color: Ui.Theme.fg2
        textFormat: Text.PlainText
    }
    component Action: Button {
        id: btn
        property bool primary: false
        property bool danger: false
        height: 30
        implicitWidth: implicitContentWidth + 24
        opacity: enabled ? 1 : 0.55
        contentItem: Caption {
            text: btn.text
            color: btn.primary ? "white" : btn.danger ? Ui.Theme.danger : Ui.Theme.fg
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            color: btn.primary ? (btn.down ? Ui.Theme.primaryDeep : Ui.Theme.primary)
                               : btn.danger ? Ui.Theme.dangerSoft
                                            : (btn.down ? Ui.Theme.well : Ui.Theme.track)
            radius: 15
            border.color: btn.primary ? Ui.Theme.primaryDeep : Ui.Theme.primary
            border.width: btn.visualFocus ? 2 : 0
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
    }
    component Field: TextField {
        id: field
        Accessible.name: placeholderText
        height: 32
        font.family: Ui.Theme.fontFamily
        font.pixelSize: Ui.Theme.fsBody
        color: Ui.Theme.fg
        placeholderTextColor: Ui.Theme.fg2
        leftPadding: 10
        selectByMouse: true
        background: Rectangle {
            radius: 16
            color: Ui.Theme.track
            border.color: Ui.Theme.primary
            border.width: field.activeFocus ? 2 : 0
        }
    }

    Column {
        id: content
        x: 14; y: 14; width: parent.width - 28; spacing: 8

        Item {
            width: parent.width; height: 20
            Caption {
                anchors.verticalCenter: parent.verticalCenter
                text: "学习通账号"; color: Ui.Theme.fg
                font.pixelSize: Ui.Theme.fsTitle; font.weight: Font.DemiBold
            }
            Caption {
                objectName: "learning-account-status"
                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                text: card.info.loggedIn ? "已登录" + (card.info.phone ? " · " + card.info.phone : "")
                      : card.info.checking ? "正在确认登录状态…" : "未登录"
                color: card.info.loggedIn ? Ui.Theme.ok : Ui.Theme.fg2
            }
        }
        Caption {
            objectName: "learning-account-env"
            visible: card.info.envAvailable
            width: parent.width; wrapMode: Text.Wrap
            text: (card.info.usesEnv ? "续登时会用环境变量里的学习通账号。" : "电脑设置了学习通账号环境变量。")
                  + "退出登录不会改动系统环境变量。"
        }
        Flow {
            width: parent.width; spacing: 8
            Action {
                objectName: "learning-account-open"
                enabled: card.info.ready && !card.info.busy
                visible: !card.formOpen
                primary: !card.info.loggedIn
                text: card.info.loggedIn || card.info.checking ? "切换账号" : "登录学习通"
                onClicked: {
                    confirmExit.stop()
                    card.formOpen = true
                    phone.forceActiveFocus()
                }
            }
            Action {
                objectName: "learning-account-exit"
                visible: card.info.loggedIn || (card.info.checking && card.info.ready) || card.info.hasLocal || card.info.usesEnv
                enabled: !card.info.busy
                danger: confirmExit.running
                text: confirmExit.running ? "确认退出" : "退出登录"
                onClicked: {
                    if (!confirmExit.running) {
                        confirmExit.start()
                        return
                    }
                    confirmExit.stop()
                    card.closeForm()
                    LearningAccount.logout()
                }
            }
        }
        Column {
            visible: card.formOpen
            width: parent.width; spacing: 8
            Flow {
                width: parent.width; spacing: 8
                Field {
                    id: phone; objectName: "learning-phone"
                    width: Math.min(parent.width, 154); maximumLength: 11
                    placeholderText: "学习通手机号"
                    inputMethodHints: Qt.ImhDigitsOnly | Qt.ImhSensitiveData
                    enabled: !card.info.busy
                    onAccepted: password.forceActiveFocus()
                }
                Field {
                    id: password; objectName: "learning-password"
                    width: Math.min(parent.width, 176)
                    placeholderText: "学习通密码"; echoMode: TextInput.Password
                    inputMethodHints: Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                    enabled: !card.info.busy
                    onAccepted: card.submit()
                }
            }
            CheckBox {
                id: remember; objectName: "learning-remember"
                width: parent.width
                enabled: !card.info.busy
                text: "在这台电脑上加密保存账号密码（会话过期自动续登）"
                indicator: Rectangle {
                    x: remember.leftPadding
                    y: (remember.height - height) / 2
                    width: 18; height: 18; radius: 5
                    color: remember.checked ? Ui.Theme.primary : Ui.Theme.track
                    border.color: remember.visualFocus ? Ui.Theme.primary : Ui.Theme.lineSolid
                    border.width: remember.visualFocus ? 2 : 1
                    Caption {
                        anchors.centerIn: parent
                        visible: remember.checked
                        text: "✓"; color: "white"; font.weight: Font.Bold
                    }
                }
                contentItem: Caption {
                    leftPadding: remember.indicator.width + remember.spacing
                    text: remember.text; wrapMode: Text.Wrap
                    verticalAlignment: Text.AlignVCenter
                }
            }
            Flow {
                width: parent.width; spacing: 8
                Action {
                    objectName: "learning-login"
                    enabled: !card.info.busy && phone.text.trim().length > 0 && password.text.length > 0
                    text: "登录"; primary: true
                    onClicked: card.submit()
                }
                Action {
                    enabled: !card.info.busy
                    text: "取消"
                    onClicked: card.closeForm()
                }
            }
        }
        Column {
            visible: card.info.paused
            width: parent.width; spacing: 8
            Caption {
                objectName: "learning-9010"
                width: parent.width; wrapMode: Text.Wrap
                text: "学习通需要 9010 验证，已暂停自动巡检。请看图输入 4–6 位字母或数字，或在网页验证后刷新待办。"
                color: Ui.Theme.danger
            }
            Flow {
                width: parent.width; spacing: 8
                Action {
                    objectName: "learning-captcha-fetch"
                    text: "获取验证码图片"; primary: !card.info.captcha
                    enabled: !card.info.busy && !DBridge.refreshing && !Bridge.scanning
                    onClicked: {
                        code.clear()
                        LearningAccount.get_captcha()
                    }
                }
                Action {
                    text: "打开学习通网页"
                    onClicked: Qt.openUrlExternally("https://i.chaoxing.com/")
                }
                Action {
                    text: "网页已验证，刷新待办"
                    enabled: !card.info.busy && !DBridge.refreshing && !Bridge.scanning
                    onClicked: {
                        LearningAccount.close_captcha()
                        DBridge.refreshHw()
                    }
                }
            }
            Flow {
                width: parent.width; spacing: 8
                visible: !!card.info.captcha
                Image {
                    id: captcha
                    objectName: "learning-captcha-image"
                    width: 116; height: 36
                    source: card.info.captcha || ""
                    cache: false; fillMode: Image.PreserveAspectFit
                    onStatusChanged: {
                        if (status === Image.Error) code.clear()
                        else if (status === Image.Ready) Qt.callLater(() => {
                            if (code.visible && captcha.status === Image.Ready) code.forceActiveFocus()
                        })
                    }
                }
                Field {
                    id: code; objectName: "learning-captcha-code"
                    width: 100; maximumLength: 6
                    placeholderText: "4–6 位验证码"
                    validator: RegularExpressionValidator { regularExpression: /[A-Za-z0-9]{4,6}/ }
                    inputMethodHints: Qt.ImhNoAutoUppercase | Qt.ImhNoPredictiveText
                    onAccepted: card.verifyCode()
                }
                Action {
                    objectName: "learning-captcha-submit"
                    text: "提交验证"; primary: true
                    enabled: !card.info.busy && captcha.status === Image.Ready && code.acceptableInput
                    onClicked: card.verifyCode()
                }
            }
            Caption {
                width: parent.width; wrapMode: Text.Wrap
                visible: captcha.status === Image.Error
                text: "图片没能加载，请重新获取。"; color: Ui.Theme.danger
            }
        }
        Caption {
            objectName: "learning-account-message"
            visible: text.length > 0
            width: parent.width; wrapMode: Text.Wrap
            text: card.info.message
            color: card.info.error ? Ui.Theme.danger : Ui.Theme.fg2
        }
    }
}
