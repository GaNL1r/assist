"""上大教务设置桥。后台同步，界面展示脱敏状态和本地缓存。"""

from datetime import date
from pathlib import Path

from PySide6.QtCore import Property, QObject, QThreadPool, Signal, Slot
from PySide6.QtWidgets import QFileDialog

from assistant.shu import MAX_BYTES, ScheduleError, make_schedule, parse_schedule
from assistant.shu_auth import LoginRequired, ShuSession
from assistant.shu_client import ShuClient
from assistant.store import Store
from xuexitong_mcp.client import expand_weeks


class ShuBridge(QObject):
    changed = Signal()
    scheduleChanged = Signal()
    examsChanged = Signal()
    _received = Signal(object, object, str)

    def __init__(self, store: Store):
        super().__init__()
        self.store = store
        self.session = ShuSession(Path(store.path).with_name("shu_session.json"))
        self.client = ShuClient(self.session)
        self._busy = False
        self._draft = []
        self._error = ""
        self._message = ""
        self._login = False
        self._methods = ()
        self._sent = False
        self._term = ("", "")
        self._exams_only = False
        self._received.connect(self._on_result)

    @Property("QVariantMap", notify=changed)
    def state(self):
        today = date.today().isoformat()
        terms = self.store.shu_terms()
        for term in terms:
            term["active"] = term["first"] <= today <= term["last"]
        names = list(dict.fromkeys(row["name"] for row in self._draft))
        last = max((max(expand_weeks(row["weeks"])) for row in self._draft), default=0)
        return {"busy": self._busy, "error": self._error, "message": self._message,
                "terms": terms, "active": any(t["active"] for t in terms),
                "count": len(names), "preview": "、".join(names[:3]), "weeks": max(16, last),
                "login": self._login, "methods": list(self._methods), "sent": self._sent}

    def _run(self, action, job):
        if self._busy:
            return
        self._busy = True
        self._error = self._message = ""
        self.changed.emit()

        def work():
            try:
                result = job()
            except LoginRequired as exc:
                self._received.emit("login-required", self.session.can_login, str(exc))
            except ScheduleError as exc:
                if action == "auth" and not self.session.can_login:
                    self._received.emit("login-required", False, str(exc))
                else:
                    self._received.emit(action, None, str(exc))
            except (OSError, RuntimeError):
                self._received.emit(action, None, "读写失败，请检查数据目录和 Windows 加密设置。")
            except Exception:
                self._received.emit(action, None, "刚刚没能完成，请稍后再试。")
            else:
                self._received.emit(action, result, "")

        QThreadPool.globalInstance().start(work)

    @Slot(str, str, bool)
    def sync(self, year, term, exams_only):
        if not self._busy and not self._draft and not self._login:
            self._term = (year.strip(), term.strip())
            self._exams_only = exams_only
            self._run("sync", self._sync)

    def _sync(self):
        result = self.client.sync(*self._term, exams_only=self._exams_only)
        if result.exams is not None:
            self.store.set_shu_exams(result.exam_term or result.term, result.exams)
        return result

    @Slot(str, str, bool)
    def login(self, user, password, remember):
        if self._login and not self._methods and not self._busy:
            self._run("auth", lambda: self.session.login(user, password, remember=remember))

    @Slot(str)
    def sendCode(self, method):
        if method in self._methods:
            self._run("sent", lambda: self.session.send_code(method))

    @Slot(str)
    def verify(self, code):
        if self._sent:
            self._run("auth", lambda: self.session.verify_code(code))

    @Slot()
    def clearSession(self):
        self._run("clear", self.session.clear)

    @Slot()
    def chooseFile(self):
        if self._busy or self._draft or self._login:
            return
        path, _ = QFileDialog.getOpenFileName(None, "导入上大个人课表", "", "个人课表 (*.json *.csv)")
        if path:
            def job():
                with Path(path).open("rb") as stream:
                    return parse_schedule(stream.read(MAX_BYTES + 1), from_csv=path.lower().endswith(".csv"))
            self._run("import", job)

    @Slot(object, object, str)
    def _on_result(self, action, result, error):
        self._busy = False
        self._error = error
        if action == "login-required":
            self._login, self._methods, self._sent = result, (), False
        elif not error:
            if action == "auth":
                if result is None:
                    self._login, self._methods, self._sent = False, (), False
                    self._run("sync", self._sync)
                    return
                self._methods = result.methods
            elif action == "sent":
                self._sent = True
                self._message = "验证码已发送，60 秒后可以再发。"
            elif action == "sync":
                self._draft = result.lessons or []
                self._error = " ".join(result.warnings)
                messages = []
                if result.lessons == []:
                    messages.append("所查学期暂无课表，可手动换个学期。")
                if result.exams is not None:
                    messages.append(f"考试已更新 · {len(result.exams)} 场")
                    self.examsChanged.emit()
                self._message = " ".join(messages)
            elif action == "import":
                self._draft = result
            elif action in ("save", "remove"):
                self._draft = []
                self.scheduleChanged.emit()
            elif action == "clear":
                self._login, self._methods, self._sent = False, (), False
                self._message = "已清除教务会话。下次同步会重新登录。"
        self.changed.emit()

    @Slot()
    def cancel(self):
        if not self._busy:
            if self._login:
                self._login, self._methods, self._sent = False, (), False
                # 结束本次授权，下一次从学校入口重新开始。
                self.session.reset_authorization()
            self._draft = []
            self._error = ""
            self.changed.emit()

    @Slot(str, int)
    def confirm(self, first, weeks):
        if self._draft:
            self._run("save", lambda: self.store.update_shu_term(first.strip(), make_schedule(self._draft, first.strip(), weeks)))

    @Slot(str)
    def remove(self, first):
        if not self._draft:
            self._run("remove", lambda: self.store.update_shu_term(first, None))
