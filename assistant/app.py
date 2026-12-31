# -*- coding: utf-8 -*-
"""桌面助手主程序：托盘常驻 + 巡检 worker + 悬浮小窗 + 详情窗。

装配关系：
  QApplication（单实例锁 QLocalServer）
   ├─ 常驻窗口（悬浮窗 / 按需加载的桌面组件）
   ├─ DetailWindow（动态/作业/设置）
   ├─ QSystemTrayIcon（菜单：立即巡检/详情/隐藏小窗/退出）
   ├─ ScanWorker（QThread 跑 Watcher + 提醒引擎 + 快照组装）
   └─ QTimer（周期触发 + 启动补跑：距 last_scan 超周期立即扫）
"""
import json
import logging
import os
import re
import sys
import time
import traceback
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path

# 自举包路径：开机自启/直接 pythonw app.py 时 sys.path[0] 是 assistant/
# 而不是仓库根，没有这行 from assistant.paths 直接 ModuleNotFoundError
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from assistant.paths import ROOT


from PySide6.QtCore import (QAbstractNativeEventFilter, Qt, QMetaObject,  # noqa: E402
                            QThread, QTimer, QUrl, Signal, Slot, QObject)
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap  # noqa: E402
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtWidgets import (QApplication, QMenu,  # noqa: E402
                               QSystemTrayIcon)

from assistant.notify import Notifier  # noqa: E402
from assistant.desktop import desktop_view  # noqa: E402
from assistant.reminders import ReminderEngine, in_class_now, in_dnd  # noqa: E402
from assistant.snapshot import (active_course_names,  # noqa: E402
                                build_snapshot, task_view,
                                exam_summary, exams_view,
                                notices_view,
                                progress_view, week_grid)
from assistant.store import Store  # noqa: E402
from assistant.watcher import Watcher  # noqa: E402
from assistant.ui.bridge import Bridge  # noqa: E402
from assistant.ui.desktop import create_desktop, fit_desktop, refresh_shade  # noqa: E402
from assistant.ui.detail import load_settings, save_settings  # noqa: E402
from assistant.ui.detail_bridge import DetailBridge  # noqa: E402
from assistant.ui.shu import ShuBridge  # noqa: E402
from assistant.ui.shell_window import ShellWindow  # noqa: E402
from assistant.ui.window_motion import WindowMotion, place_floating  # noqa: E402
from xuexitong_mcp.client import AntispiderError  # noqa: E402
from xuexitong_mcp.tasks import wait_between_requests  # noqa: E402
from assistant.learning_account import LearningAccount, LOGIN_GUIDE  # noqa: E402
from assistant.ui.learning_account import LearningAccountBridge  # noqa: E402

log = logging.getLogger("app")
LOCK_NAME = "xuexitong-assistant-singleton"
QML_DIR = Path(__file__).resolve().parent / "ui" / "qml"

FULL_SCAN_HOURS = 20   # 每天最多 1 次全量基线重扫（距上次 >20h 才做）

# 全局热键：Alt+Shift+C 唤起/隐藏小窗（RegisterHotKey + 原生消息过滤）
WM_HOTKEY = 0x0312
MOD_ALT, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0004, 0x4000


class _HotkeyFilter(QAbstractNativeEventFilter):
    """WM_HOTKEY 只在本进程窗口的消息队列里，Qt 事件循环线程回调（安全）。"""

    def __init__(self, cb):
        super().__init__()
        self._cb = cb

    def nativeEventFilter(self, event_type, message):
        try:
            if event_type == b"windows_generic_MSG":
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self._cb(int(msg.wParam))
        except Exception:
            pass
        return False


def tray_icon(color: str = "#1B6FD8") -> QIcon:
    """程序化生成托盘图标：花形印章 + 白色学仕帽（与 QML Logo 同形）。"""
    import math

    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QPainterPath, QPolygonF

    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.Antialiasing)
    # 花形 seal：8 点圆周 + 每段 Q 曲线（控制点在外鼓半径上）
    cx = cy = 32.0
    r = 22.0
    bulge = 1.14
    n = 8
    pts = []
    for i in range(n):
        a = 2 * math.pi * i / n - math.pi / 2
        pts.append(QPointF(cx + r * math.cos(a), cy + r * math.sin(a)))
    path = QPainterPath()
    for i in range(n):
        am = 2 * math.pi * i / n - math.pi / 2 + math.pi / n
        R = r * bulge
        if i == 0:
            path.moveTo(pts[0])
        path.quadTo(QPointF(cx + R * math.cos(am), cy + R * math.sin(am)),
                    pts[(i + 1) % n])
    path.closeSubpath()
    qp.setPen(Qt.NoPen)
    qp.setBrush(QColor(color))
    qp.drawPath(path)
    # 学仕帽：菱形帽板 + 横帽檐 + 中心流苏（白色，与 Glyphs kindCap 同构）
    qp.setBrush(QColor("white"))
    qp.drawPolygon(QPolygonF([QPointF(32, 15), QPointF(46, 25),
                              QPointF(32, 35), QPointF(18, 25)]))
    qp.drawRoundedRect(QRectF(23.5, 37, 17, 3), 1.5, 1.5)
    qp.drawEllipse(QPointF(32, 26), 2.2, 2.2)
    qp.end()
    return QIcon(pm)


class ScanWorker(QObject):
    """巡检线程：所有网络 IO 在这，绝不阻塞 UI。

    触发方式：UI 线程 emit trigger 信号 → 槽在本对象所属线程（worker 线程）
    执行。绝不能直接调 do_scan()——直接调用永远在调用者线程跑，会把网络
    IO 拉回 UI 线程（nitpick P0 实锤过）。
    """

    trigger = Signal(bool)               # UI → worker：开始巡检（full）
    hw_request = Signal()                # UI → worker：取作业看板数据
    hw_ready = Signal()                  # worker → UI：待办缓存已更新
    extras_request = Signal(str)         # UI → worker：exams/notices/progress
    extras_ready = Signal(str, bool)     # worker → UI：kind, 是否成功
    snapshot_ready = Signal(dict, bool)      # snap, ddl_force
    scan_done = Signal(int, str)          # 事件数, 时间文本
    scan_state = Signal(bool)             # worker → UI：扫描中（小窗同步图标转）
    toast_request = Signal(str, str, str)  # 标题, 正文, 点击跳转tab（空=不可点）

    startup_trigger = Signal(bool)
    account_state = Signal(dict)
    account_done = Signal(dict, bool, str)
    captcha_ready = Signal(str)
    captcha_done = Signal(bool)

    def __init__(self, client, store, notifier, settings, *, account=None):
        super().__init__()
        self.client = client
        self.store = store
        self.notifier = notifier
        self.settings = settings
        self.account = account
        self.watcher = Watcher(client, store)
        self.engine = ReminderEngine(store, settings)
        self._busy = False
        self._scanned = False
        self._extra_busy: set[str] = set()   # 手动刷新去重：连点不叠加扫描
        self.stopping = False            # 退出旗标：扫描循环尽快收尾
        # 跨线程信号连接：moveToThread 后这些槽在 worker 线程执行
        self.trigger.connect(self._on_trigger)
        self.startup_trigger.connect(self._on_startup_trigger)
        self.hw_request.connect(self._on_hw_request)
        self.extras_request.connect(self._on_extras_request)

    @Slot()
    def restore_account(self) -> None:
        """在巡检线程加载会话，设置页只接收脱敏状态。"""
        self.account.restore()
        self.client = self.watcher.client = self.account.client
        self.account_state.emit(self.account.state())

    @Slot(str, str, bool)
    def login_account(self, phone: str, password: str, remember: bool) -> None:
        ok, message = self.account.sign_in(phone, password, remember)
        if ok:
            self.client = self.watcher.client = self.account.client
            self.watcher.fresh_deadlines = []
        if self.store.antispider_paused:
            self._save_pause()
        self.account_done.emit(self.account.state(), ok, message)
        if ok:
            self.account.message = ""
            self.do_scan()

    @Slot()
    def logout_account(self) -> None:
        ok, message = self.account.sign_out()
        if ok:
            self.watcher.fresh_deadlines = []
        self.account_done.emit(self.account.state(), ok, message)

    @Slot()
    def fetch_captcha(self):
        if not self.stopping:
            self.captcha_ready.emit(self.account.fetch_captcha())

    @Slot()
    def clear_captcha(self):
        self.account.clear_captcha()

    @Slot(str)
    def verify_captcha(self, code):
        if self.stopping:
            return
        try:
            ok = self.account.verify_captcha(code)
        except Exception:
            ok = False
        self.captcha_done.emit(ok)
        if ok:
            try:
                wait_between_requests(1.5, lambda: self.stopping)
            except InterruptedError:
                return
            self._on_hw_request()

    def _save_pause(self):
        """发布暂停状态，不再用普通失败提示覆盖上次缓存。"""
        try:
            self.store.save()
        except Exception:
            log.warning("没能保存暂停状态，本次运行仍会暂停巡检")
        self.hw_ready.emit()

    def _can_sync(self) -> bool:
        return not self.stopping and (self.account is None or self.account.can_sync())

    def _report_login(self) -> None:
        if self.account:
            self.account.note_sync()
            self.account_state.emit(self.account.state())

    @Slot(bool)
    def _on_startup_trigger(self, full: bool) -> None:
        if not self._scanned:
            self.do_scan(full)

    @Slot(bool)
    def _on_trigger(self, full: bool) -> None:
        self.do_scan(full)

    @Slot()
    def _on_hw_request(self) -> None:
        if not self._can_sync():
            if not self.store.antispider_paused:
                self.watcher._failed_login()
            self.hw_ready.emit()
            return
        try:
            self.watcher.refresh_tasks(stop_check=lambda: self.stopping)
            if self.account:
                self.account.clear_captcha()
            self.store.save()
        except Exception:
            log.warning("待办刷新失败")
            from xuexitong_mcp.tasks import issue
            if not self.store.antispider_paused:
                self.store.set_deadlines([], [issue("同步")])
        finally:
            self._report_login()
            self.hw_ready.emit()

    @Slot(str)
    def _on_extras_request(self, kind: str) -> None:
        """详情窗手动刷新：worker 线程拉数写缓存，完成后回 UI 重推。

        同类请求在跑时直接忽略（任务点逐课查询要十几秒，连点会叠加）。
        """
        if self.store.antispider_paused or not self._can_sync():
            self.extras_ready.emit(kind, False)
            return
        if kind in self._extra_busy:
            return
        self._extra_busy.add(kind)
        ok = True
        try:
            with self.store.protect_scan():
                if kind == "exams" or kind == "exams_progress":
                    self.watcher._scan_exams(manual=True)
                    ok = not any(e["source"] == "考试" for e in self.store.task_issues())
                    if kind == "exams_progress":
                        ok = self.watcher.refresh_progress(lambda: self.stopping, force=True) and ok
                elif kind == "notices":
                    items = self.client.fetch_notices(limit=30)
                    self.store.set_notices(items if isinstance(items, list) else [])
                elif kind == "progress":
                    ok = self.watcher.refresh_progress(stop_check=lambda: self.stopping, force=True)
            self.store.save()
        except AntispiderError:
            self._save_pause()
            ok = False
        except Exception:
            log.debug("详情数据刷新失败")
            ok = False
        finally:
            self._extra_busy.discard(kind)
            self._report_login()
        self.extras_ready.emit(kind, ok)

    def do_scan(self, full: bool = False) -> None:
        if self._busy:
            log.info("上一轮还没跑完，跳过本次触发")
            return
        if self.store.antispider_paused or not self._can_sync():
            return
        self._busy = self._scanned = True
        try:
            self._scan(full)
        except Exception:
            log.warning("巡检没有完成")
            from xuexitong_mcp.tasks import issue
            if not self.store.antispider_paused:
                self.store.set_deadlines([], [issue("同步")])
            self.hw_ready.emit()
        finally:
            self._busy = False
            self._report_login()

    def _scan(self, full: bool) -> None:
        self.scan_state.emit(True)
        try:
            self._scan_inner(full)
        finally:
            self.scan_state.emit(False)

    def _scan_inner(self, full: bool) -> None:
        # 快照先行：只用缓存（落盘+进程内），秒出，绝不碰网络
        try:
            self.snapshot_ready.emit(build_snapshot(self.client, self.store,
                                                    refresh=False), False)
        except Exception:
            log.debug("首帧快照失败：%s", traceback.format_exc())

        events = self.watcher.scan_once(
            full=full, stop_check=lambda: self.stopping)
        if self.store.antispider_paused:
            self._save_pause()
            return
        highs = [e for e in events if e.get("priority") == "high"
                 and not e.get("silent")]
        if highs:
            n = len(highs)
            title = f"学习通有 {n} 条新动态" if n > 1 else "学习通新动态"
            body = "\n".join(
                f"【{e.get('tag')}】{e.get('course')} {e.get('title')}"
                + (f" · {e['detail']}" if e.get("detail")
                   and e.get("kind") == "hwscore" else "")
                for e in highs[:4])
            self.toast_request.emit(title, body, "动态")
            if self.settings.get("email_enabled"):
                self.notifier.send_email(highs)

        # 渐进 DDL 提醒（silent 的入补弹队列，下课/出免打扰时段补弹）
        try:
            rows = self._today_rows()
            now = datetime.now()
            from assistant.reminders import in_class_now, in_dnd
            still_silent = in_class_now(rows, now) or in_dnd(
                now, self.settings.get("dnd", "23:00-07:30"))
            dl_items = self.watcher.fresh_deadlines
            # 忽略要挡提醒引擎（"不再提醒"是承诺）：喂引擎前先滤掉
            ig = set(self.store.hw_ignores())
            dl = {"items": [row for row in (dl_items or []) if not self.store.hw_is_ignored(row, ig)]}
            # 提醒聚合一条发，别连弹 N 个横幅（Windows 同源通知有限流）
            remind_msgs = []
            for r in self.engine.check(dl, rows):
                self.store.append_timeline(r)
                if r.get("silent"):
                    self.store.push_pending(r)
                else:
                    remind_msgs.append(r.get("text", ""))
            if remind_msgs:
                self.toast_request.emit("截止提醒", "\n".join(remind_msgs[:4]),
                                        "作业")
            if not still_silent:
                pending = self.store.pop_pending(now, include_custom=False)
                if pending:
                    body = "\n".join(p.get("text", "") for p in pending[:4])
                    if body:
                        self.toast_request.emit("刚刚下课，补个提醒", body, "作业")
        except Exception:
            log.debug("提醒引擎跳过：%s", traceback.format_exc())

        snap = build_snapshot(self.client, self.store, refresh=False)
        self.snapshot_ready.emit(snap, True)   # bool=ddl_force
        self.store.save()

    def _today_rows(self) -> list[dict]:
        try:
            today = datetime.now().date()
            sched = self.store.get_display_schedule(today)
            from assistant.snapshot import (course_colors, set_course_colors,
                                            week_lessons, week_of)
            from xuexitong_mcp.widget import lesson_rows
            set_course_colors(course_colors(sched.get("lessons", [])))
            wk = week_of(sched, today)
            return lesson_rows(week_lessons(sched, wk),
                               sched.get("curriculum", {}), wk, today)
        except Exception:
            return []


class _ToastRelay(QObject):
    """Toast 点击回调（windows-toasts 监听线程）→ Qt 信号 → UI 线程。"""
    triggered = Signal(str)


class App(QObject):
    def __init__(self, **kwargs):
        qapp = QApplication(sys.argv)
        super().__init__()
        self.settings = load_settings()
        self.store = Store(str(ROOT / "store.json"))
        self.notifier = Notifier(self.settings)

        self.qapp = qapp
        self.qapp.setQuitOnLastWindowClosed(False)
        self.qapp.setApplicationName("学习通小助手")

        # 悬浮窗和详情窗常驻，桌面组件首次切换时才创建，共用一个 QML 引擎。
        self.bridge = Bridge(get_position=self._load_pos,
                             save_pos=self._save_pos)
        self.detail_bridge = DetailBridge(
            settings=self.settings,
            save_cb=self._save_detail_settings,
            refresh_hw_cb=lambda: self.worker.hw_request.emit(),
            refresh_extra_cb=lambda k: self.worker.extras_request.emit(k),
            notice_read_cb=self._on_notice_read, task_edit_cb=self._edit_task)
        self.engine = QQmlApplicationEngine()
        self.engine.addImportPath(str(QML_DIR))
        self.shu = ShuBridge(self.store)
        self.shu.scheduleChanged.connect(self._on_schedule_changed)
        self.shu.examsChanged.connect(self._push_extras)
        self.learning_account = LearningAccountBridge()
        self.engine.rootContext().setContextProperty("LearningAccount", self.learning_account)
        self.engine.rootContext().setContextProperty("Shu", self.shu)
        self.engine.rootContext().setContextProperty("Bridge", self.bridge)
        self.engine.rootContext().setContextProperty("DBridge",
                                                     self.detail_bridge)
        # 注意：engine.load(list) 在 PySide6 有 qt_isinstance 泛型 bug，逐个加载
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / "Main.qml")))
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / "DetailWindow.qml")))
        if len(self.engine.rootObjects()) < 2:
            raise RuntimeError("QML 加载失败（看上方 stderr 的 qml 警告）")
        self.floating_win = self.engine.rootObjects()[0]
        self.floating_motion = WindowMotion(self.floating_win, snap=24)
        self.floating_win.setProperty("motion", self.floating_motion)
        self.floating_shell = ShellWindow(self.floating_win)
        place_floating(self.floating_win, self._load_pos())
        self.widget = self.floating_win
        self.desktop_win = None
        self._latest_snapshot = {}
        self._desktop_data = None
        self.detail_win = self.engine.rootObjects()[1]
        self.bridge.actionTriggered.connect(self.on_widget_action)
        # 单窗口在场：详情窗可见性联动（隐藏→按原状态唤回小窗）
        self._mini_visible_before_detail = False
        self._detail_pos: tuple[int, int] | None = None
        self.detail_win.visibleChanged.connect(self._on_detail_visibility)
        # Toast 点击跳转：回调在外部线程，信号转发回 UI 线程
        self._toast_relay = _ToastRelay()
        self._toast_relay.triggered.connect(lambda tab: self.show_detail(tab))
        self.bridge.hwOpenRequested.connect(self._on_open_hw)
        self.bridge.hwIgnoreRequested.connect(self._on_ignore_hw)
        self.detail_bridge.hwOpenRequested.connect(self._on_open_hw)
        self.detail_bridge.hwIgnoreRequested.connect(self._on_ignore_hw)
        self.detail_bridge.icsRequested.connect(self._on_export_ics)
        self.worker_thread = QThread()
        self.worker = ScanWorker(None, self.store, self.notifier, self.settings,
                                 account=LearningAccount(ROOT, self.store))
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.restore_account)

        self._build_tray()
        self._wire()
        self._register_hotkey()
        self._schedule(startup_scan=kwargs.get("startup_scan", True))
        self._week_offset = 0
        # 首帧数据（纯缓存）+ 60s 心跳：状态翻牌/预备铃/下课补弹
        self._push_all()
        if self.settings.get("display_mode") == "desktop" and not kwargs.get("floating_only"):
            try:
                self.widget = self._get_widget("desktop")
                self.display_action.setChecked(True)
            except RuntimeError:
                log.exception("桌面组件加载失败，已回退到悬浮窗")
                self.settings["display_mode"] = "floating"
                self.detail_bridge.set_settings(self.settings)
                self.tray.showMessage("学习通小助手", "桌面组件加载失败，已回退到悬浮窗")
        self.classup_engine = ReminderEngine(self.store, self.settings)
        self.tick_timer = QTimer(singleShot=True, timerType=Qt.PreciseTimer, timeout=self._on_tick)
        self._schedule_tick()

    # ---------- 数据推送（UI 线程，纯缓存计算） ----------

    def _on_schedule_changed(self) -> None:
        self._week_offset = 0
        self._push_all()

    def _push_all(self) -> None:
        try:
            self._on_snapshot(build_snapshot(None, self.store,
                                             refresh=False))
        except Exception:
            log.debug("首帧推送失败：%s", traceback.format_exc())

    def _push_grid(self) -> None:
        try:
            self.bridge.set_grid(week_grid(self.store, self._week_offset))
        except Exception:
            log.debug("周网格失败：%s", traceback.format_exc())

    def _push_extras(self, *, refresh_tasks=True) -> None:
        """考试/通知/任务点（纯缓存计算）→ 小窗摘要 + 详情窗列表。"""
        try:
            if refresh_tasks:
                self._refresh_ddl(force=False)
            view = exams_view(self.store.get_display_exams())
            text, sub, cnt, ongoing = exam_summary(view)
            pv = progress_view(self.store.get_progress(),
                               active_course_names(self.store) or None)
            pv["date"] = self.store.progress_date
            self.bridge.set_extras(text, sub, cnt, ongoing,
                                   pv["totalLeft"], pv["coursesLeft"])
            self.detail_bridge.set_exams(view)
            self.detail_bridge.set_progress(pv)
            self.detail_bridge.set_notices(notices_view(self.store.get_notices()))
        except Exception:
            log.debug("extras 推送失败：%s", traceback.format_exc())

    def _schedule_tick(self) -> None:
        # 复用已有心跳，按整分对齐时钟，并在休眠唤醒后重新对齐。
        self.tick_timer.start(60000 - int(time.time() * 1000) % 60000)

    def _on_tick(self) -> None:
        """每分钟：刷新课程状态（进行中→已结束翻牌）+ 预备铃 + 补弹。"""
        self._schedule_tick()
        if self.widget is self.desktop_win and self.widget.isVisible():
            refresh_shade(self.widget)
        now = datetime.now()
        # 跨零点：周次进位，翻周浏览态重置回本周（别无声跳一周）
        if now.date() != getattr(self, "_tick_date", None):
            self._tick_date = now.date()
            self._week_offset = 0
            self.shu.changed.emit()
        snap = build_snapshot(None, self.store, now, refresh=False)
        self._on_snapshot(snap)
        rows = snap.get("rows", [])
        wrote = False
        try:
            for e in self.classup_engine.check_classup(rows, now):
                self.store.append_timeline(e)
                self.notifier.toast_text("上课提醒", e.get("text", ""))
                self.bridge.set_events(self.store.timeline(20))
                wrote = True
        except Exception:
            log.debug("预备铃跳过：%s", traceback.format_exc())
        try:
            reminders = self.classup_engine.check_custom(rows, now)
            ready = []
            for event in reminders:
                self.store.append_timeline(event)
                if event["silent"]:
                    self.store.push_pending(event)
                else:
                    ready.append(event["text"])
            if ready:
                self.notifier.toast_text("待办截止提醒", "\n".join(ready[:4]))
            if reminders:
                self.bridge.set_events(self.store.timeline(20))
                self.detail_bridge.set_timeline(self.store.timeline(60))
                wrote = True
        except Exception:
            log.debug("手动待办提醒跳过")
        # 出免打扰或下课后补弹，没有课表也会上报。
        if not in_class_now(rows, now) and not in_dnd(now, self.settings.get("dnd", "23:00-07:30")):
            pending = self.store.pop_pending(now)
            if pending:
                body = "\n".join(p.get("text", "") for p in pending[:4])
                self.notifier.toast_text("补个截止提醒", body)
                wrote = True
        if wrote:
            self.store.save()   # 两次扫描之间的写尽快落盘（崩溃不丢）

    def _on_week_requested(self, offset: int) -> None:
        # clamp 到学期范围（与 week_grid 内部钳制一致，点边不白点）
        sched = self.store.get_display_schedule()
        from assistant.snapshot import week_of
        cur_wk = week_of(sched, datetime.now().date())
        maxw = int(sched.get("curriculum", {}).get("maxWeek") or 0)
        lo, hi = 1 - cur_wk, (maxw - cur_wk if maxw else 30)
        self._week_offset = max(lo, min(hi, int(offset)))
        self._push_grid()

    # ---------- 位置持久化 ----------

    def _load_pos(self):
        try:
            with open(ROOT / "widget_geometry.json", encoding="utf-8") as f:
                d = json.load(f)
            return (int(d["x"]), int(d["y"]))
        except Exception:
            return None

    def _save_pos(self, x: int, y: int) -> None:
        try:
            with open(ROOT / "widget_geometry.json", "w", encoding="utf-8") as f:
                json.dump({"x": x, "y": y}, f)
        except Exception:
            pass

    # ---------- 桌面组件和悬浮窗切换 ----------

    def _desktop_view(self, private: bool) -> dict:
        now = datetime.now()
        tomorrow = self.store.get_display_schedule(now.date() + timedelta(days=1))
        return desktop_view(self._latest_snapshot, self.detail_bridge.board,
                            tomorrow, now=now, private=private)

    def _get_widget(self, mode: str):
        if mode != "desktop":
            return self.floating_win
        if self.desktop_win is None:
            layout = self.settings.get("desktop_layout") or {}
            if not isinstance(layout, dict):
                layout = {}
            view = self._desktop_view(layout.get("private") is True)
            self.desktop_win = create_desktop(self.engine, layout, view)
            self._desktop_data = view
            self.desktop_win.layoutEdited.connect(self._save_desktop_layout)
            self.desktop_win.positionEdited.connect(self._save_desktop_position)
        return self.desktop_win

    def _refresh_desktop(self) -> None:
        if self.widget is self.desktop_win:
            view = self._desktop_view(self.widget.property("privateMode"))
            if view != self._desktop_data:
                self._desktop_data = view
                self.widget.setProperty("view", view)

    def _save_display_preferences(self, **changes) -> bool:
        # 仅变动界面偏好，不重启巡检计时器，不改开机启动项。
        try:
            save_settings({**self.settings, **changes})
        except (RuntimeError, OSError):
            log.exception("保存显示偏好失败")
            self.tray.showMessage("学习通小助手", "显示偏好未保存，请检查本地数据目录")
            return False
        self.settings.update(changes)
        self.detail_bridge.set_settings(self.settings)
        return True

    def _save_desktop_layout(self) -> None:
        fit_desktop(self.desktop_win)
        self._save_desktop_position()

    def _save_desktop_position(self) -> None:
        w = self.desktop_win
        refresh_shade(w)
        layout = {"x": w.x(), "y": w.y(), "zoom": w.property("zoom"),
                  "auto_place": w.property("autoPlace"), "shade": w.property("shade"),
                  "folded": w.property("folded"), "private": w.property("privateMode")}
        self._refresh_desktop()
        self._save_display_preferences(desktop_layout=layout)

    def _select_widget(self, window) -> None:
        self.display_action.setChecked(window is self.desktop_win)
        if self.widget is window:
            return
        self.widget.hide()
        self.widget = window
        self._refresh_desktop()
        if self.detail_win.isVisible():
            self._mini_visible_before_detail = True
        else:
            self._show_widget()

    def _switch_from_tray(self, checked: bool) -> None:
        mode = "desktop" if checked else "floating"
        try:
            window = self._get_widget(mode)
        except RuntimeError:
            log.exception("桌面组件加载失败")
            self.tray.showMessage("学习通小助手", "无法加载桌面组件，保留原显示模式")
        else:
            if self._save_display_preferences(display_mode=mode):
                self._select_widget(window)
        self.display_action.setChecked(self.widget is self.desktop_win)

    def _show_widget(self) -> None:
        if self.widget is self.desktop_win:
            fit_desktop(self.widget)
            self.widget.showNormal()
            self.widget.lower()
            # Qt 在显示 Tool 窗时会重设 Owner。置底完成后再绑定 Explorer。
            self.widget.shell.ensure()
        else:
            self.widget.show()

    # ---------- 装配 ----------

    def _wire(self) -> None:
        self.learning_account.login_requested.connect(self.worker.login_account)
        self.learning_account.logout_requested.connect(self.worker.logout_account)
        self.learning_account.captcha_requested.connect(self.worker.fetch_captcha)
        self.learning_account.verify_requested.connect(self.worker.verify_captcha)
        self.learning_account.clear_requested.connect(self.worker.clear_captcha)
        self.worker.captcha_ready.connect(self.learning_account.show_captcha)
        self.worker.captcha_done.connect(self.learning_account.finish_captcha)
        self.worker_thread.finished.connect(self.worker.clear_captcha)
        self.worker.account_state.connect(self._update_scan_timer)
        self.worker.account_done.connect(self._update_scan_timer)
        self.worker.account_state.connect(self.learning_account.sync_state)
        self.worker.account_done.connect(self.learning_account.finish)
        self.worker.account_done.connect(self._on_account_done)
        self.worker.snapshot_ready.connect(self._on_snapshot)
        # 成员方法槽：接收者上下文在 UI 线程，自动队列连接；
        # 裸 lambda 是直连，会在 worker 线程里碰 GUI 对象
        self.worker.toast_request.connect(self._on_toast)
        self.worker.scan_done.connect(self._on_scan_done)
        self.worker.scan_state.connect(self.bridge.set_scanning)
        self.bridge.weekRequested.connect(self._on_week_requested)
        # 详情窗作业页：刷新走 worker 线程，结果回 UI 渲染
        self.worker.hw_ready.connect(self._on_hw_ready)
        self.worker.extras_ready.connect(self._on_extras_ready)
        self.detail_bridge.hwChanged.connect(self._refresh_desktop)

    @Slot(dict)
    def _update_scan_timer(self, state):
        if state.get("paused"):
            self.timer.stop()
        elif self._scan_paused and not self.worker.stopping:
            self.timer.start()
        self._scan_paused = bool(state.get("paused"))

    @Slot(dict, bool, str)
    def _on_account_done(self, _state: dict, ok: bool, _message: str) -> None:
        if ok:
            self._week_offset = 0
            self._push_all()

    @Slot(str, bool)
    def _on_extras_ready(self, kind: str, ok: bool) -> None:
        self.detail_bridge.set_refreshing(False)
        self._push_extras()
        self.detail_bridge.settingsApplied.emit(
            "请到设置 → 学习通账号完成验证" if self.store.antispider_paused else
            "已刷新" if ok else "刷新失败，稍后再试" if self.learning_account.state["loggedIn"]
            else LOGIN_GUIDE)

    def _on_notice_read(self, key: str) -> None:
        self.store.mark_notice_read(key)
        self.store.save()
        self._push_extras()

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(tray_icon())
        self.tray.setToolTip("学习通小助手")
        self.tray_menu = m = QMenu()
        m.addAction("检查新动态", self.scan_now)
        m.addAction("打开详情", self.show_detail)
        m.addAction("显示/隐藏组件", self.toggle_widget)
        self.display_action = m.addAction("桌面组件模式")
        self.display_action.setCheckable(True)
        self.display_action.triggered.connect(self._switch_from_tray)
        m.addAction("设置", lambda: self.show_detail("设置"))
        m.addSeparator()
        m.addAction("退出", self.quit)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(
            lambda reason: self.toggle_widget()
            if reason == QSystemTrayIcon.DoubleClick else None)
        self.tray.show()

    def _schedule(self, startup_scan: bool = True) -> None:
        """周期 + 补跑：启动时距 last_scan 超一个周期立即扫。"""
        self.worker_thread.start()
        interval = max(5, self.settings.get("scan_interval_min", 30)) * 60 * 1000
        self.timer = QTimer(interval=interval, timeout=self._auto_scan)
        self._scan_paused = self.store.antispider_paused
        if not self._scan_paused:
            self.timer.start()
        if not startup_scan or self.store.antispider_paused:
            return

        from datetime import datetime as _dt
        last = self.store.last_full_scan
        need_full = True
        if last:
            try:
                need_full = (_dt.now() - _dt.fromisoformat(last)).total_seconds() \
                    > FULL_SCAN_HOURS * 3600
            except ValueError:
                pass
        # 启动补跑（延迟 3s 等 UI 稳定；emit 信号让网络 IO 落在 worker 线程）
        QTimer.singleShot(3000, lambda: self.worker.startup_trigger.emit(need_full))
        log.info("调度就绪：常规 %d 分钟一轮；本次启动将做%s",
                 interval // 60000, "全量扫" if need_full else "常规扫")

    # ---------- 全局热键 ----------

    def _register_hotkey(self) -> None:
        """Alt+Shift+C 全局唤起/隐藏小窗（被占用则静默跳过，托盘仍可用）。"""
        import ctypes
        try:
            # 悬浮窗的句柄在切换模式后仍保留，不重复注册全局热键。
            hwnd = int(self.floating_win.winId())
            ok = ctypes.windll.user32.RegisterHotKey(
                None if hwnd == 0 else hwnd, 1,
                MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, ord("C"))
            if not ok:
                log.warning("热键注册失败（可能被其他程序占用）：Alt+Shift+C")
                return
            self._hotkey_hwnd = hwnd
            self._last_hotkey = 0.0
            self._hotkey_filter = _HotkeyFilter(
                lambda _id: self._on_hotkey())
            self.qapp.installNativeEventFilter(self._hotkey_filter)
            log.info("全局热键就绪：Alt+Shift+C 唤起小窗")
        except Exception:
            log.debug("热键不可用：%s", traceback.format_exc())

    def _on_hotkey(self) -> None:
        """防抖：系统偶发重发一次按压产生两条 WM_HOTKEY，连切两次等于没切。
        MOD_NOREPEAT 已挡按住狂闪，这里只需盖住双发。"""
        import time
        now = time.monotonic()
        if now - self._last_hotkey < 0.15:
            return
        self._last_hotkey = now
        self.toggle_widget()

    def _unregister_hotkey(self) -> None:
        try:
            import ctypes
            if getattr(self, "_hotkey_hwnd", None) is not None:
                ctypes.windll.user32.UnregisterHotKey(self._hotkey_hwnd, 1)
        except Exception:
            pass

    # ---------- 动作 ----------

    def _auto_scan(self):
        if not self.store.antispider_paused:
            self.worker.trigger.emit(False)

    def scan_now(self) -> None:
        if self.store.antispider_paused:
            self.show_detail("设置")
            return
        self.worker.trigger.emit(False)   # 反馈=小窗同步图标旋转，不发托盘气泡

    def show_detail(self, tab: str = "") -> None:
        idx = {"动态": 0, "待办": 1, "作业": 1, "考试": 2, "通知": 3, "设置": 4}.get(tab, 0)
        if tab:
            self.detail_bridge.gotoTab(idx)
        # 单窗口在场：小窗是常驻置顶 Tool 窗，详情窗在场时若不退场，
        # 会浮在详情窗内容上面（"背景出现小窗蓝字"的叠影就是这么来的）
        if not self.detail_win.isVisible():
            self._mini_visible_before_detail = self.widget.isVisible()
            if self._mini_visible_before_detail:
                self.widget.hide()
            self._place_detail()
        QMetaObject.invokeMethod(self.detail_win, "requestOpen")
        self.detail_win.raise_()
        self.detail_win.requestActivate()
        if idx == 1 and not self.store.antispider_paused and not self.store.last_scan and not self.bridge.scanning:
            self.detail_bridge.refreshHw()
        self.detail_bridge.set_timeline(self.store.timeline(limit=60))
        self._push_extras()

    def _place_detail(self) -> None:
        """详情窗落位：优先上次的记忆位（在屏内），否则居中于小窗所在屏。"""
        w = self.detail_win
        scr = (self.qapp.screenAt(self.widget.geometry().center())
               or self.qapp.primaryScreen())
        if self._detail_pos is not None:
            x, y = self._detail_pos
            if scr.geometry().contains(x + 120, y + 120):
                w.setX(x)
                w.setY(y)
                return
        g = scr.availableGeometry()
        w.setX(g.left() + (g.width() - int(w.width())) // 2)
        w.setY(max(g.top() + 40,
                   g.top() + (g.height() - int(w.height())) // 3))

    def _on_detail_visibility(self, visible: bool) -> None:
        if visible:
            return
        self.learning_account.close_captcha()
        self._detail_pos = (int(self.detail_win.x()), int(self.detail_win.y()))
        if self._mini_visible_before_detail:
            self._show_widget()
            self._mini_visible_before_detail = False

    def toggle_widget(self) -> None:
        # 先等详情窗退出动画结束，再让 visibleChanged 唤回当前组件。
        if self.detail_win.isVisible():
            self._mini_visible_before_detail = True
            QMetaObject.invokeMethod(self.detail_win, "requestClose")
            return
        if self.widget.isVisible() and self.widget.visibility() != self.widget.Visibility.Minimized:
            self.widget.hide()
        else:
            self._show_widget()

    @Slot(str, str, str)
    def _on_toast(self, title: str, body: str, tab: str = "") -> None:
        cb = None
        if tab:
            def cb(t=tab, relay=self._toast_relay):
                relay.triggered.emit(t)
        self.notifier.toast_text(title, body, on_click=cb)

    # ---------- R2：作业直达 / 忽略 / ics 导出 ----------

    def _on_open_hw(self, url: str, course: str, title: str) -> None:
        """在学习通打开作业页（无链接兜底课程页）+ 复制作业名。"""
        from PySide6.QtGui import QDesktopServices
        if title:
            self.qapp.clipboard().setText(title)
        target = url or ""
        if not target:
            # 缓存行里带的课程页兜底（worker 预算好，UI 线程不碰网）
            for r in self.store.get_deadlines():
                if r.get("course") == course and r.get("title") == title:
                    target = r.get("courseUrl", "") or ""
                    break
        if target:
            QDesktopServices.openUrl(QUrl(target))
            self.notifier.toast_text(
                "正在打开学习通",
                f"作业名已复制：{title[:30]}\n首次需在浏览器登录一次学习通")
        else:
            self.notifier.toast_text("暂时打不开这份作业",
                                     "点 ⟳ 刷新作业列表后再试")

    def _on_ignore_hw(self, course: str, title: str, url: str = "") -> None:
        self.store.ignore_hw(course, title, url)
        self.store.save()
        self._refresh_ddl()
        self.notifier.toast_text("已从看板隐藏", "详情窗作业页底部可全部恢复")

    def _on_unignore_all(self) -> None:
        self._edit_task("restore")

    def _edit_task(self, action: str, *args) -> str:
        """保存本地待办或清理结果，并刷新所有窗口。"""
        operations = {"add": self.store.add_custom_todo, "done": self.store.set_custom_todo_done,
                      "delete": self.store.delete_custom_todo, "hide": self.store.ignore_expired_hw,
                      "restore": self.store.unignore_hw_all}
        try:
            operations[action](*args)
        except ValueError as exc:
            return str(exc)
        except (OSError, RuntimeError):
            return "没能保存这次更改，请检查数据目录后再试。"
        self._refresh_ddl()
        return ""

    def _on_export_ics(self) -> None:
        """课表缓存 → .ics（手机日历导入；复用协议层 build_ics）。"""
        sched = self.store.get_display_schedule()
        lessons = sched.get("lessons") or []
        if not lessons:
            self.detail_bridge.settingsApplied.emit("课表还没同步，稍后再导")
            return
        try:
            from xuexitong_mcp.client import build_ics
            text = build_ics(lessons, sched.get("curriculum", {}))
        except Exception as e:
            self.detail_bridge.settingsApplied.emit(f"导出失败：{e}")
            return
        from PySide6.QtWidgets import QFileDialog
        desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        if not os.path.isdir(desktop):
            desktop = os.path.expanduser("~")
        # parent 必须是 QWidget；detail_win 是 QQuickWindow，传了直接 TypeError
        path, _ = QFileDialog.getSaveFileName(
            None, "导出课表", os.path.join(desktop, "课表.ics"),
            "日历文件 (*.ics)")
        if not path:
            return
        if not path.lower().endswith(".ics"):
            path += ".ics"   # 不自动补后缀，手机日历认不出无后缀文件
        try:
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)   # build_ics 已是 CRLF，newline="" 防二次转换
        except OSError as e:
            self.detail_bridge.settingsApplied.emit(f"写入失败：{e}")
            return
        self.detail_bridge.settingsApplied.emit(f"已导出：{os.path.basename(path)}")

    def _refresh_ddl(self, *, force=True) -> None:
        board = task_view(self.store)
        rows = [row for row in board["items"] if row["kind"] in ("作业", "待办")]
        self.bridge.set_ddl(rows, force=force)
        self.detail_bridge.set_board(board)
        ignores = set(self.store.hw_ignores())
        hidden = sum(self.store.hw_is_ignored(row, ignores) for row in self.store.get_deadlines())
        self.bridge.set_ignored(hidden)
        self.detail_bridge.set_hw_ignored(hidden)
        self._refresh_desktop()

    @Slot()
    def _on_hw_ready(self) -> None:
        self.detail_bridge.set_refreshing(False)
        self._refresh_ddl()
        self._push_extras(refresh_tasks=False)

    def _save_detail_settings(self, merged: dict):
        """详情窗保存：校验→落盘→生效，返回 (ok, 提示)。"""
        try:
            merged["scan_interval_min"] = max(5, min(240,
                int(merged.get("scan_interval_min", 30))))
            dnd = str(merged.get("dnd", "")).strip()
            m2 = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", dnd)
            # 形状 + 值域都查：25:99 这种"合法形状非法值"存进去，
            # in_dnd 会静默走错分支，免打扰悄悄失效
            bad = not m2 or any(
                int(g) >= (24 if i % 2 == 0 else 60)
                for i, g in enumerate(m2.groups()))
            if dnd and bad:
                return False, "免打扰时段格式不对，应像 23:00-07:30"
            merged["dnd"] = dnd
            mode = merged.get("display_mode", "floating")
            if mode not in ("desktop", "floating"):
                return False, "显示模式无效"
            window = self._get_widget(mode)
            save_settings(merged)
            from assistant.ui.detail import set_autostart
            set_autostart(bool(merged.get("autostart")))
            self.on_settings(merged)
            self._select_widget(window)
            return True, "已保存"
        except Exception as e:
            log.error("保存设置失败：%s", e)
            return False, f"保存失败：{e}"

    def _on_scan_done(self, n: int, t: str) -> None:
        self.tray.setToolTip(
            f"学习通小助手 — 上次检查 {t}（{n} 条新动态）")

    def on_widget_action(self, name: str) -> None:
        if name == "scan_now":
            self.scan_now()
        elif name == "open_detail":
            self.show_detail()
        elif name == "open_detail_hw":
            self.show_detail(tab="作业")
        elif name == "open_detail_exam":
            self.show_detail(tab="考试")
        elif name == "open_settings":
            self.show_detail(tab="设置")
        elif name == "hw_unignore_all":
            self._on_unignore_all()
        elif name == "mark_read":
            self.store.mark_read()
            self.store.save()
            self._push_all()          # 刷新未读角标
        elif name == "hide":
            self.widget.hide()

    def on_settings(self, new_settings: dict) -> None:
        self.settings = new_settings
        self.worker.settings = new_settings
        self.notifier.settings = new_settings
        interval = max(5, new_settings.get("scan_interval_min", 30)) * 60 * 1000
        self.timer.setInterval(interval)
        self.tray.setToolTip("学习通小助手")

    @Slot(dict, bool)
    def _on_snapshot(self, snap: dict, ddl_force: bool = False) -> None:
        self._latest_snapshot = snap
        self.bridge.set_snapshot(snap)
        self.bridge.set_events(self.store.timeline(limit=20))
        self.detail_bridge.set_timeline(self.store.timeline(limit=60))
        self._refresh_ddl(force=ddl_force)
        self._push_grid()
        self._push_extras(refresh_tasks=False)

    def run(self) -> int:
        code = self.qapp.exec()
        self.store.save()
        try:   # 先收引擎再退出：销毁期 QML 绑定读到 null 刷 TypeError 噪声
            self.engine.deleteLater()
            self.qapp.processEvents()
        except Exception:
            pass
        return code

    def quit(self) -> None:
        self.store.save()
        self._unregister_hotkey()
        self.worker.stopping = True   # 让扫描循环尽快收尾
        self.worker_thread.quit()
        # 一轮扫描分钟级，等满 30s 防 QThread 活着被析构崩溃
        if not self.worker_thread.wait(30000):
            log.warning("worker 线程 30s 未收尾，放弃等待")
        self.qapp.quit()


def already_running() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(LOCK_NAME)
    if sock.waitForConnected(200):
        sock.disconnectFromServer()
        return True
    QLocalServer.removeServer(LOCK_NAME)   # 清理崩溃残留
    return False


# 命名互斥量句柄（必须留在全局引用里，进程退出才释放）
_mutex_handle = None


def _grab_mutex() -> bool:
    """Windows 命名互斥量做单例仲裁。QLocalServer 的具名管道允许多实例
    listen 同名（双冷启动实测两个都返回 True），锁不住。

    坑：ctypes 里跨调用读 kernel32.GetLastError() 会拿到被中间调用
    覆盖的陈旧值（双击 bat 双冷启动实测双双漏过）——必须
    use_last_error=True + ctypes.get_last_error() 紧跟原生调用。
    """
    global _mutex_handle
    import ctypes
    ERROR_ALREADY_EXISTS = 183
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _mutex_handle = k32.CreateMutexW(None, False, f"Global\\{LOCK_NAME}")
    return not (_mutex_handle and ctypes.get_last_error() == ERROR_ALREADY_EXISTS)


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if "--screenshot" in sys.argv:
        return _screenshot_mode()
    if already_running():
        print("学习通小助手已在运行（托盘可见）")
        return 0
    if not _grab_mutex():   # 双冷启动竞态：管道探测都失败时靠互斥量兜底
        print("学习通小助手已在运行（互斥锁被占）")
        return 0
    from xuexitong_mcp.storage import StorageError
    try:
        app = App()
    except (StorageError, OSError) as exc:
        from PySide6.QtWidgets import QMessageBox
        _qt = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.critical(None, "无法读取本地数据", str(exc))
        return 1
    server = QLocalServer()
    if not server.listen(LOCK_NAME):   # 锁没拿到（同名管道被占）必须退出，
        print("学习通小助手已在运行（锁被占用）")  # 否则就双实例双托盘了
        return 0
    app._show_widget()
    return app.run()


def _screenshot_mode() -> int:
    """调试模式：启动→等首帧数据→迷你态+四页各截一张 PNG→退出（不进托盘）。

    注意：QQuickWindow 离屏帧在窗口高度动画后不重绘（黑块假象，之前踩过），
    所以每步都等动画跑完再截。
    """
    out = sys.argv[sys.argv.index("--screenshot") + 1] \
        if len(sys.argv) > sys.argv.index("--screenshot") + 1 else "shot.png"
    base = out.replace(".png", "")
    app = App(startup_scan=False, floating_only=True)
    app.widget.show()

    def shoot(path: str):
        app.qapp.processEvents()
        # QQuickWindow 离屏 grab 在高度动画后不重绘（黑块假象），必须截
        # 屏幕合成后的窗口区域
        win = app.widget
        scr = win.screen() if hasattr(win, "screen") else app.qapp.primaryScreen()
        img = scr.grabWindow(0, int(win.x()), int(win.y()),
                             int(win.width()), int(win.height()))
        img.save(path)
        print("saved:", path, img.width(), "x", img.height())

    def step(i: int):
        if i > 3:
            # 拍详情窗前收掉置顶小窗（单窗口在场；混拍会叠影）
            app.widget.hide()
            detail_step(0)   # 小窗四页拍完 → 详情窗五页
            return
        app.bridge.set_tab(i)
        # 900ms：页内入场 stagger（封顶 8×35ms）+ 160ms 渐变要播完，
        # 500ms 会截到半场（上轮"花屏叠印"假象的来源）
        QTimer.singleShot(900, lambda: (shoot(f"{base}_t{i}.png"), step(i + 1)))

    def _img_blank(img) -> bool:
        """全图同色 = 离屏帧没重绘（黑块/白块假象，历史坑）。"""
        if img is None or img.isNull():
            return True
        qi = img.toImage() if hasattr(img, "toImage") else img
        s = qi.scaled(24, 24)
        first = s.pixelColor(0, 0)
        return all(s.pixelColor(x, y) == first
                   for y in range(24) for x in range(24))

    def grab_detail_win(path: str) -> None:
        from PySide6.QtCore import Qt
        w = app.detail_win
        # 普通窗口会被任何置顶窗口（视频播放器/终端）盖住，区域截屏
        # 就截到别人了。临时把自己也置顶 → 区域截屏 → 撤销置顶。
        old_flags = w.flags()
        w.setFlags(old_flags | Qt.WindowStaysOnTopHint)
        w.show()   # 换 flags 会重建原生窗口，显式保显示
        w.raise_()
        w.requestActivate()
        app.qapp.processEvents()
        time.sleep(0.15)   # 等窗口管理器重排 z 序
        app.qapp.processEvents()
        m = w.frameMargins()
        img = w.screen().grabWindow(
            0, int(w.x() - m.left()), int(w.y() - m.top()),
            int(w.width() + m.left() + m.right()),
            int(w.height() + m.top() + m.bottom()))
        w.setFlags(old_flags)
        img.save(path)
        print("saved:", path, img.width(), "x", img.height())

    def detail_step(i: int):
        if i > 4:
            # 调试模式专用硬退：App.quit() 会因 worker 线程悬住退不干净
            # （实测残留僵尸进程占着全局热键）。截图模式无状态要保。
            print("screenshot done")
            sys.stdout.flush(); sys.stderr.flush()
            import os
            os._exit(0)
        app.detail_bridge.gotoTab(i)
        app.detail_win.show()
        app.detail_win.raise_()
        QTimer.singleShot(900,
                          lambda: (grab_detail_win(f"{base}_d{i}.png"),
                                   detail_step(i + 1)))

    def first():
        # 光标停在哪就拍进哪（上轮"幻影文字层"= 鼠标箭头被当缺陷报了两轮），
        # 拍前统一挪到主屏右下角
        try:
            import ctypes
            sg = app.qapp.primaryScreen().geometry()
            ctypes.windll.user32.SetCursorPos(sg.right() - 4, sg.bottom() - 4)
        except Exception:
            pass
        shoot(base + "_mini.png")
        QMetaObject.invokeMethod(app.widget, "toggleMode")
        QTimer.singleShot(500, lambda: step(0))

    QTimer.singleShot(6000, first)   # 等快照数据到位
    return app.qapp.exec()


if __name__ == "__main__":
    raise SystemExit(main())
