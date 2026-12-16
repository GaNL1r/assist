"""向设置页提供脱敏的学习通状态与后台操作。"""

from PySide6.QtCore import QObject, Property, Signal, Slot


class LearningAccountBridge(QObject):
    changed = Signal()
    login_requested = Signal(str, str, bool)
    logout_requested = Signal()
    signedIn = Signal()

    def __init__(self):
        super().__init__()
        self._state = {"busy": False, "ready": False, "loggedIn": False,
                       "checking": True, "phone": "", "usesEnv": False,
                       "envAvailable": False, "hasLocal": False, "message": "", "error": False}

    @Property("QVariantMap", notify=changed)
    def state(self):
        return self._state.copy()

    def _update(self, **changes):
        state = {**self._state, **changes}
        if state != self._state:
            self._state = state
            self.changed.emit()

    @Slot(dict)
    def sync_state(self, state):
        if self._state["busy"] or self._state["error"]:
            state = {**state, "message": self._state["message"]}
        self._update(ready=True, **state)

    @Slot(dict, bool, str)
    def finish(self, state, ok, message):
        self._update(**{**state, "message": message}, ready=True, busy=False, error=not ok)
        if ok and state["loggedIn"]:
            self.signedIn.emit()

    @Slot(str, str, bool)
    def login(self, phone, password, remember):
        if self._state["ready"] and not self._state["busy"]:
            self._update(busy=True, error=False, message="正在登录…")
            self.login_requested.emit(phone, password, remember)

    @Slot()
    def logout(self):
        if self._state["ready"] and not self._state["busy"]:
            self._update(busy=True, error=False, message="正在退出…")
            self.logout_requested.emit()
