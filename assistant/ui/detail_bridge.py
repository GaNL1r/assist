# -*- coding: utf-8 -*-
"""详情窗 QML 桥：时间线/作业看板/设置 读写。

设置保存走 app 注入的回调（校验+落盘+生效链在 python 侧），
QML 只收集字段。
"""
from PySide6.QtCore import QObject, Property, Signal, Slot


class DetailBridge(QObject):
    timelineChanged = Signal()
    hwChanged = Signal()
    examsChanged = Signal()           # 考试看板（含任务点进度区）
    noticesChanged = Signal()         # 通知中心列表
    tabRequested = Signal(int)        # python → QML：打开时落到指定页
    settingsApplied = Signal(str)     # python → QML：保存结果提示文案
    displayModeChanged = Signal(str)  # 托盘切换后同步设置页
    refreshingChanged = Signal()      # 手动刷新进行中（⟳ 旋转反馈）
    hwOpenRequested = Signal(str, str, str)   # url, course, title → app
    hwIgnoreRequested = Signal(str, str, str)  # course, title, url → app
    icsRequested = Signal()                   # 导出课表 .ics → app
    ignoredChanged = Signal()
    taskMessageChanged = Signal()

    def __init__(self, parent=None, settings=None, save_cb=None,
                 refresh_hw_cb=None, refresh_extra_cb=None,
                 notice_read_cb=None, task_edit_cb=None):
        super().__init__(parent)
        self._settings = dict(settings or {})
        self._save_cb = save_cb or (lambda d: None)
        self._refresh_hw_cb = refresh_hw_cb or (lambda: None)
        self._refresh_extra_cb = refresh_extra_cb or (lambda k: None)
        self._notice_read_cb = notice_read_cb or (lambda k: None)
        self._task_edit_cb = task_edit_cb or (lambda *_: "")
        self._task_message = ""
        self._timeline: list = []
        self._board = {"items": [], "total": 0, "complete": False, "urgent": 0,
                       "counts": {"作业": 0, "考试": 0, "任务点": 0, "活动": 0, "待办": 0}, "points_left": 0,
                       "completedTodos": [], "expiredHomework": 0,
                       "warning": "正在读取待办…", "issues": []}
        self._exams: list = []
        self._notices: list = []
        self._progress = {"rows": [], "otherRows": [], "totalLeft": 0,
                          "coursesLeft": 0, "hasData": False, "date": ""}
        self._refreshing = False
        self._ignored_hw = 0

    # ---------- 数据注入（app 线程） ----------

    def set_timeline(self, events: list) -> None:
        from assistant.snapshot import course_color
        rows = []
        for e in events[:60]:
            cbg, cfg = course_color(e.get("course", ""))
            rows.append({
                "course": e.get("course", ""),
                "title": e.get("title", ""),
                "detail": (e.get("detail", "") or "")[:120],
                "tag": e.get("tag", ""),
                "priority": e.get("priority", "low"),
                "time": (e.get("time", "") or "")[5:16].replace("T", " "),
                "cbg": cbg, "cfg": cfg,
            })
        if rows != self._timeline:
            self._timeline = rows
            self.timelineChanged.emit()

    def set_board(self, board: dict) -> None:
        if self._board != board:
            self._board = board
            self.hwChanged.emit()

    def set_exams(self, rows: list) -> None:
        """仅在融合后的考试缓存有变化时更新考试页。"""
        if rows != self._exams:
            self._exams = rows
            self.examsChanged.emit()

    def set_notices(self, rows: list) -> None:
        if rows != self._notices:
            self._notices = rows
            self.noticesChanged.emit()

    def set_progress(self, d: dict) -> None:
        if d != self._progress:
            self._progress = d
            self.examsChanged.emit()   # 任务点区挂在考试页，共用一个通知

    def set_refreshing(self, on: bool) -> None:
        if on != self._refreshing:
            self._refreshing = on
            self.refreshingChanged.emit()

    def set_hw_ignored(self, n: int) -> None:
        if n != self._ignored_hw:
            self._ignored_hw = n
            self.ignoredChanged.emit()

    # ---------- QML 属性 ----------

    @Property("QVariantList", notify=timelineChanged)
    def timeline(self): return self._timeline

    @Property("QVariantMap", notify=hwChanged)
    def board(self): return self._board

    @Property("QVariantList", notify=examsChanged)
    def exams(self): return self._exams

    @Property("QVariantList", notify=noticesChanged)
    def notices(self): return self._notices

    @Property("QVariantMap", notify=examsChanged)
    def progress(self): return self._progress

    @Property(bool, notify=refreshingChanged)
    def refreshing(self): return self._refreshing

    @Property(int, notify=ignoredChanged)
    def hwIgnored(self): return self._ignored_hw

    @Property("QVariantMap", constant=True)
    def settings(self):
        # 已保存的授权码只交给通知模块，界面只需知道是否已配置。
        values = dict(self._settings)
        values["smtp_configured"] = bool(values.pop("smtp_pass", ""))
        return values

    def set_settings(self, settings: dict) -> None:
        changed = self._settings.get("display_mode") != settings.get("display_mode")
        self._settings = dict(settings)
        if changed:
            self.displayModeChanged.emit(settings.get("display_mode", "floating"))

    # ---------- QML → Python ----------

    @Slot("QVariantMap")
    def saveSettings(self, vals) -> None:
        merged = dict(self._settings)
        merged.update({k: vals.get(k) for k in (
            "theme", "display_mode", "scan_interval_min", "toast_enabled", "dnd",
            "autostart", "email_enabled", "email_to", "smtp_host",
            "smtp_user", "smtp_pass") if k in vals})
        if vals.get("smtp_pass") is None:
            merged["smtp_pass"] = self._settings.get("smtp_pass", "")
        ok, msg = self._save_cb(merged)
        if ok:
            self.set_settings(merged)
        self.settingsApplied.emit(msg or ("已保存" if ok else "保存失败"))

    @Slot()
    def refreshHw(self) -> None:
        if not self._refreshing:
            self.set_refreshing(True)
            self._refresh_hw_cb()

    @Slot(str)
    def refreshExtra(self, kind: str) -> None:
        """kind: exams / exams_progress / notices / progress（worker 取数）。"""
        self.set_refreshing(True)
        self._refresh_extra_cb(str(kind))

    @Slot(str)
    def markNoticeRead(self, key: str) -> None:
        self._notice_read_cb(str(key))

    @Property(str, notify=taskMessageChanged)
    def taskMessage(self):
        return self._task_message

    def _edit_task(self, action, *args):
        message = self._task_edit_cb(action, *args) if action else ""
        if self._task_message != message:
            self._task_message = message
            self.taskMessageChanged.emit()

    @Slot(str, str, str, result=str)
    def addTodo(self, title, course, deadline):
        self._edit_task("")
        return self._task_edit_cb("add", title, course, deadline)

    @Slot(str, bool)
    def setTodoDone(self, todo_id, done):
        self._edit_task("done", todo_id, done)

    @Slot(str)
    def deleteTodo(self, todo_id):
        self._edit_task("delete", todo_id)

    @Slot()
    def hideExpiredHomework(self):
        self._edit_task("hide")

    @Slot(str, str, str)
    def openHw(self, url: str, course: str, title: str) -> None:
        self.hwOpenRequested.emit(url, course, title)

    @Slot(str, str, str)
    def ignoreHw(self, course: str, title: str, url: str) -> None:
        self.hwIgnoreRequested.emit(course, title, url)

    @Slot()
    def unignoreAll(self) -> None:
        self._edit_task("restore")

    @Slot()
    def exportIcs(self) -> None:
        self.icsRequested.emit()

    @Slot(int)
    def gotoTab(self, tab: int) -> None:
        self.tabRequested.emit(int(tab))
