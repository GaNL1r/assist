"""向设置页提供脱敏的学习通状态与后台操作。"""

from PySide6.QtCore import QObject, Property, Signal, Slot

from xuexitong_mcp.client import valid_captcha_code


class LearningAccountBridge(QObject):
    changed = Signal()
    login_requested = Signal(str, str, bool)
    logout_requested = Signal()
    signedIn = Signal()
    captcha_requested = Signal()
    verify_requested = Signal(str)
    clear_requested = Signal()

    def __init__(self):
        super().__init__()
        self._fetching = False
        self._discarded_fetches = 0
        self._state = {"paused": False, "captcha": "", "busy": False, "ready": False, "loggedIn": False,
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
        if not state.get("paused") and self._state["paused"]:
            self.close_captcha()
        if self._state["busy"] or (self._state["error"] and state.get("paused") == self._state["paused"]):
            state = {**state, "message": self._state["message"]}
        if self._state["paused"] and not state.get("paused"):
            self._update(error=False)
        self._update(ready=True, **state)

    @Slot(dict, bool, str)
    def finish(self, state, ok, message):
        self._update(**{**state, "captcha": "", "message": message}, ready=True, busy=False, error=not ok)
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

    @Slot()
    def get_captcha(self):
        if self._state["paused"] and not self._state["busy"]:
            self._fetching = True
            self._update(busy=True, captcha="", error=False, message="正在获取验证码…")
            self.captcha_requested.emit()

    @Slot(str)
    def show_captcha(self, url):
        # 同一 worker 顺序回传；关闭后重新打开也不能显示上一张图。
        if self._discarded_fetches:
            self._discarded_fetches -= 1
            return
        if not self._fetching:
            return
        self._fetching = False
        self._update(busy=False, captcha=url, error=not url,
                     message="" if url else "没能获取图片，请稍后再试或打开学习通网页。")

    @Slot(str)
    def verify(self, code):
        code = code.strip()
        if self._state["captcha"] and not self._state["busy"] and valid_captcha_code(code):
            self._update(busy=True, captcha="", error=False, message="正在验证…")
            self.verify_requested.emit(code)

    @Slot(bool)
    def finish_captcha(self, ok):
        self._update(busy=False, error=not ok, paused=not ok, captcha="",
                     message="验证通过，正在刷新待办。" if ok else "验证没通过，请重新获取图片。")

    @Slot()
    def close_captcha(self):
        if self._fetching or self._state["captcha"]:
            if self._fetching:
                self._discarded_fetches += 1
            self._update(captcha="", busy=False, message="", error=False)
            self._fetching = False
            self.clear_requested.emit()
