"""桌面组件的离线回归。Qt 测试只用临时目录，不注册热键、托盘或网络巡检。"""
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistant.desktop import desktop_view
from assistant.snapshot import build_snapshot, task_view
from assistant.store import Store
from xuexitong_mcp.tasks import issue

NOW = datetime(2026, 9, 6, 18, 0)  # 周日，明天为第二教学周


def populate(store):
    store.set_schedule({
        "curriculum": {"firstWeekDate": 1788105600000, "maxWeek": 16,
                       "lessonTimeConfigArray": ["8:00-8:50", "9:00-9:50"]},
        "lessons": [
            {"name": "上周一的课", "weeks": "1", "dayOfWeek": 1, "beginNumber": 1},
            {"name": "操作系统", "weeks": "2", "dayOfWeek": 1, "beginNumber": 2,
             "location": "B302", "teacherName": "不展示教师"},
        ],
    })
    store.set_deadlines([{"course": "操作系统", "key": "11|22", "title": "调度实验",
                          "deadline_dt": NOW + timedelta(hours=24), "url": "private-link"}])
    store.set_exams([{"name": "期末考试", "course": "数据结构", "start": NOW + timedelta(hours=2)}])
    store.set_activities([{"course": "交互设计", "title": "小组作业", "key": "12|23", "id": "5",
                           "status": "已完成 1/3", "source": "任务包"}], [])
    store.set_progress([{"course": "计算机网络", "done": 3, "total": 8}])


class DesktopViewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(str(Path(directory.name) / "store.json"))

    def view(self, now=NOW, private=False):
        snap = build_snapshot(None, self.store, now, refresh=False)
        return desktop_view(snap, task_view(self.store, now), self.store.get_schedule(),
                            now=now, private=private)

    def test_schedule_crosses_week_and_day(self):
        populate(self.store)
        lesson = self.view()["lesson"]
        self.assertEqual(lesson["name"], "操作系统")
        self.assertIn("明天 09:00", lesson["detail"])
        self.assertIn("今天 09:00", self.view(NOW + timedelta(hours=14))["lesson"]["detail"])
        self.assertEqual(self.view(NOW + timedelta(hours=15))["lesson"]["label"], "正在上课")
        self.assertEqual(self.view(NOW + timedelta(hours=16))["lesson"]["name"], "今天的课已结束")

    def test_initial_empty_and_failed_are_distinct(self):
        initial = self.view()
        self.assertFalse(initial["complete"])
        self.assertIn("尚未同步", initial["warning"])
        self.assertIn("尚未同步", initial["lesson"]["name"])
        populate(self.store)
        self.store.set_deadlines([], [issue("作业", {"name": "操作系统", "courseid": 11, "clazzid": 22})])
        failed = self.view()
        self.assertFalse(failed["complete"])
        self.assertTrue(any(row["stale"] for row in failed["items"]))
        self.assertIn("读取不完整", failed["warning"])
        self.store.set_deadlines([])
        self.store.set_activities([], [])
        self.store.set_progress([])
        self.store.set_exams([])
        self.assertTrue(self.view()["complete"])
        self.assertEqual(self.view()["items"], [])

    def test_summary_filter_and_private_projection(self):
        populate(self.store)
        data = self.view()
        self.assertEqual((data["total"], data["urgent"]), (4, 2))
        self.assertEqual([r["kind"] for r in data["items"] if r["urgent"]], ["考试", "作业"])
        self.assertNotRegex(json.dumps(data, ensure_ascii=False), "private-link|11[|]22|不展示教师")
        private = self.view(private=True)
        self.assertEqual((private["total"], private["urgent"]), (4, 2))
        self.assertNotRegex(json.dumps(private, ensure_ascii=False), "操作系统|B302|考试|实验|private-link")
        self.assertEqual(private["items"], [])
        self.store.ignore_hw("操作系统", "调度实验", "private-link")
        self.assertEqual(self.view()["urgent"], 1)


@unittest.skipUnless(sys.platform == "win32", "Windows 桌面助手")
class LauncherTests(unittest.TestCase):
    def test_batch_returns_while_windowless_child_runs(self):
        import shutil
        import subprocess
        import time
        import venv

        source = Path(__file__).resolve().parents[1]
        directory = tempfile.TemporaryDirectory()
        try:
            temp = directory.name
            root = Path(temp) / "有空格的 Assist"
            venv.EnvBuilder(with_pip=False).create(root / ".venv")
            for ext in ("bat", "pyw"):
                shutil.copyfile(source / f"学习通小助手.{ext}", root / f"学习通小助手.{ext}")
            # 模拟应用等待启动器返回，不启动 Qt、托盘、网络或真实账户。
            package = root / "assistant"
            package.mkdir()
            (package / "__init__.py").touch()
            (package / "app.py").write_text(
                "import ctypes, pathlib, time\n"
                "wnd = ctypes.windll.kernel32.GetConsoleWindow()\n"
                "visible = ctypes.windll.user32.IsWindowVisible(wnd)\n"
                "import os\n"
                "root = pathlib.Path.cwd()\n"
                "os.chdir(root.parent.parent)\n"
                "for _ in range(500):\n"
                "    if (root / 'returned').exists():\n"
                "        (root / ('visible' if visible else 'windowless')).touch()\n"
                "        break\n"
                "    time.sleep(0.02)\n", encoding="utf-8")
            subprocess.run([os.environ["COMSPEC"], "/d", "/c", str(root / "学习通小助手.bat")],
                           cwd=temp, check=True, timeout=5, capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            (root / "returned").touch()
            for _ in range(250):
                if (root / "windowless").exists() or (root / "visible").exists():
                    break
                time.sleep(0.02)
            self.assertTrue((root / "windowless").exists())
        finally:
            # 写出结果时 venv 跳板可能尚未退出，Windows 仍锁着临时 python.exe。
            deadline = time.monotonic() + 5
            while True:
                try:
                    directory.cleanup()
                    break
                except PermissionError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)

    def test_autostart_uses_same_launcher_without_touching_registry(self):
        from assistant.ui import detail

        with patch.object(detail, "winreg") as registry:
            detail.set_autostart(True)
            command = registry.SetValueEx.call_args.args[-1]
            self.assertNotIn(r".venv\Scripts\pythonw.exe", command)
            self.assertTrue(command.endswith(('学习通小助手.pyw"', '学习通小助手.bat"')))
            registry.QueryValueEx.return_value = (command, registry.REG_SZ)
            self.assertIs(detail.autostart_enabled(), True)
            detail.set_autostart(False)
            registry.DeleteValue.assert_called_once()
            registry.QueryValueEx.side_effect = FileNotFoundError
            self.assertIs(detail.autostart_enabled(), False)


@unittest.skipUnless(sys.platform == "win32", "Windows 桌面助手")
class WallpaperTests(unittest.TestCase):
    def test_fill_crop_uses_panel_region_and_ignores_small_highlights(self):
        from PySide6.QtCore import QRect, QSize
        from PySide6.QtGui import QImage

        from assistant.ui.wallpaper import FALLBACK_SHADE, region_shade

        # 2:1 图在方屏上居中裁切，左、右边界各有 50 像素不显示。
        image = QImage(200, 100, QImage.Format_RGB32)
        image.fill(0xFFFFFF)
        for y in range(100):
            for x in range(50, 100):
                image.setPixel(x, y, 0x252527)
        image.setPixel(63, 40, 0xFFFFFF)
        size = QSize(1000, 1000)
        self.assertLess(region_shade(image, size, QRect(0, 0, 500, 1000)), 20)
        self.assertGreater(region_shade(image, size, QRect(500, 0, 500, 1000)), 75)
        self.assertEqual(region_shade(QImage(), size, QRect(0, 0, 30, 30)), FALLBACK_SHADE)

    def test_static_background_cache_and_manual_fallback(self):
        from PySide6.QtCore import QRect, QSize
        from PySide6.QtGui import QImage

        from assistant.ui import wallpaper

        self.addCleanup(wallpaper.thumbnail.cache_clear)
        panel = QRect(0, 0, 400, 600)
        size = QSize(1920, 1080)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(wallpaper, "QGuiApplication") as gui, \
                patch("win32gui.SystemParametersInfo") as current:
            gui.platformName.return_value = "windows"
            path = Path(folder) / "静态图.png"
            image = QImage(1600, 900, QImage.Format_RGB32)
            image.fill(0xEEEEEE)
            self.assertTrue(image.save(str(path)))
            current.return_value = str(path)
            shade = wallpaper.wallpaper_shade(size, panel)
            self.assertGreater(shade, 70)
            with patch.object(wallpaper, "QImageReader", side_effect=AssertionError("重复解码")):
                self.assertEqual(wallpaper.wallpaper_shade(size, panel), shade)
                current.return_value = r"\\server\share\picture.png"
                self.assertEqual(wallpaper.wallpaper_shade(size, panel), wallpaper.FALLBACK_SHADE)
            path.write_bytes(b"invalid")
            os.utime(path, (1, 1))
            current.return_value = str(path)
            self.assertEqual(wallpaper.wallpaper_shade(size, panel), wallpaper.FALLBACK_SHADE)


@unittest.skipUnless(sys.platform == "win32", "Windows 桌面助手")
class DesktopWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, XXT_HOME=str(home), QT_QPA_PLATFORM="offscreen",
                                      QT_QUICK_BACKEND="software",
                                      CHAOXING_PHONE="", CHAOXING_PASSWORD=""))
        from PySide6.QtCore import QEvent

        from assistant import app, ui
        stack.enter_context(patch.object(app, "ROOT", home))
        stack.enter_context(patch.object(ui.detail, "SETTINGS_FILE", str(home / "settings.json")))
        stack.enter_context(patch.object(ui.detail, "set_autostart"))
        stack.enter_context(patch.object(app, "Notifier"))
        stack.enter_context(patch.object(app.App, "_register_hotkey"))
        stack.enter_context(patch.object(app.QSystemTrayIcon, "show"))
        stack.enter_context(patch.object(app.QSystemTrayIcon, "showMessage"))
        cls.app = app.App(startup_scan=False)
        cls.app.timer.stop()
        cls.app.tick_timer.stop()
        cls.addClassCleanup(cls.app.qapp.sendPostedEvents, None, QEvent.DeferredDelete)
        cls.addClassCleanup(cls.app.engine.deleteLater)
        cls.addClassCleanup(cls.app.quit)
        cls.startup = (cls.app.desktop_win, cls.app.settings["display_mode"])
        cls.app._show_widget()
        populate(cls.app.store)

    def setUp(self):
        app = self.app
        if app.widget is app.floating_win:
            app.display_action.trigger()
        self.win = app.widget
        self.win.setProperty("autoPlace", False)
        self.win.setProperty("shade", -1)
        self.win.setProperty("tuning", False)
        self.win.setProperty("zoom", 100)
        self.win.setProperty("folded", False)
        self.win.setProperty("privateMode", False)
        self.win.setProperty("urgentOnly", False)
        self.win.setProperty("expandedKey", "")
        self.win.setPosition(100, 20)
        app.detail_bridge.set_board(task_view(app.store, NOW))
        app._refresh_desktop()
        app._show_widget()
        app.qapp.processEvents()

    def item(self, name, window=None):
        queue = [(window or self.win).contentItem()]
        while queue:
            item = queue.pop()
            if item.objectName() == name:
                return item
            queue.extend(item.childItems())
        self.fail("找不到控件 " + name)

    def click(self, name, window=None):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        item = self.item(name, window)
        self.assertTrue(item.isVisible(), name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(window or self.win, Qt.LeftButton, Qt.NoModifier, point)
        self.app.qapp.processEvents()

    def test_visibility_filter_privacy_and_retry(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        self.assertEqual(self.startup, (None, "floating"))
        self.assertTrue(self.win.flags() & Qt.WindowStaysOnBottomHint)
        self.assertFalse(self.win.flags() & Qt.WindowStaysOnTopHint)
        self.assertFalse(self.app.floating_win.isVisible())
        self.click("desktop-urgent")
        self.assertEqual(self.item("desktop-list").property("count"), 2)
        QTest.mouseClick(self.win, Qt.LeftButton, Qt.NoModifier, QPoint(90, 266))
        self.assertIn("期末考试", self.win.property("expandedKey"))
        self.click("desktop-privacy")
        self.assertFalse(self.win.property("expandedKey"))
        self.assertEqual(self.win.property("view")["items"], [])
        self.click("desktop-fold")
        self.assertEqual(self.win.height(), 68)
        self.click("desktop-fold")
        self.assertTrue(self.win.property("privateMode"))
        self.click("desktop-privacy")
        self.click("desktop-all")
        self.assertEqual(self.item("desktop-list").property("count"), 4)
        refresh = Mock()
        with patch.object(self.app.detail_bridge, "_refresh_hw_cb", refresh):
            self.click("desktop-refresh")
            self.click("desktop-refresh")
            refresh.assert_called_once()
            self.app.detail_bridge.set_refreshing(False)
        self.app.toggle_widget()
        self.assertFalse(self.win.isVisible())
        self.app.toggle_widget()
        self.assertTrue(self.win.isVisible())

    def test_drag_resize_and_restore(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        from assistant.ui.desktop import create_desktop
        from assistant.ui.detail import load_settings
        for target in ("desktop-drag", "desktop-resize"):
            grip = self.item(target)
            start = grip.mapToScene(grip.boundingRect().center()).toPoint()
            QTest.mousePress(self.win, Qt.LeftButton, Qt.NoModifier, start)
            QTest.mouseMove(self.win, start + QPoint(32, 12))
            QTest.mouseRelease(self.win, Qt.LeftButton, Qt.NoModifier, start + QPoint(32, 12))
            self.app.qapp.processEvents()
        self.assertGreater(self.win.x(), 100)
        self.assertGreater(self.win.property("zoom"), 100)
        self.click("desktop-privacy")
        self.click("desktop-fold")
        stored = load_settings()
        self.assertEqual(stored["display_mode"], "desktop")
        restored = create_desktop(self.app.engine, stored["desktop_layout"], self.win.property("view"))
        self.assertEqual(restored.geometry(), self.win.geometry())
        self.assertTrue(restored.property("privateMode"))
        self.assertTrue(restored.property("folded"))

    def test_appearance_slider_auto_and_restore(self):
        from assistant.ui.desktop import create_desktop, refresh_shade
        from assistant.ui.detail import load_settings
        with patch("assistant.ui.desktop.wallpaper_shade", return_value=28) as sample:
            refresh_shade(self.win)
            self.assertEqual(self.win.property("strength"), 28)
            self.click("desktop-appearance")
            self.click("desktop-shade")
            self.assertEqual(self.win.property("strength"), 50)
            self.assertEqual(self.win.opacity(), 1)
            saved = load_settings()["desktop_layout"]
            self.assertEqual(saved["shade"], 50)
            restored = create_desktop(self.app.engine, saved, self.win.property("view"))
            self.assertEqual(restored.property("strength"), 50)
            sample.assert_called_once()
            sample.return_value = 78
            self.click("desktop-shade-auto")
            self.assertEqual(self.win.property("strength"), 78)
            self.assertEqual(load_settings()["desktop_layout"]["shade"], -1)
            self.click("desktop-done")
            self.assertFalse(self.win.property("tuning"))

    def test_auto_position_and_old_layout(self):
        from PySide6.QtCore import QRect

        from assistant.ui.desktop import create_desktop, fit_desktop
        from assistant.ui.detail import load_settings
        screen = Mock()
        with patch("assistant.ui.desktop.QGuiApplication") as gui:
            gui.primaryScreen.return_value = gui.screenAt.return_value = screen
            area = QRect(0, 0, 1707, 960)
            screen.availableGeometry.return_value = screen.geometry.return_value = area
            self.click("desktop-appearance")
            self.click("desktop-reset")
            self.assertTrue(load_settings()["desktop_layout"]["auto_place"])
            self.assertTrue(area.contains(self.win.geometry()))
            self.assertGreater(self.win.x(), area.width() * .70)
            origin = self.win.position()
            self.click("desktop-fold")
            self.assertEqual(origin, self.win.position())
            self.click("desktop-fold")
            area = QRect(-1280, 0, 1280, 720)
            screen.availableGeometry.return_value = screen.geometry.return_value = area
            fit_desktop(self.win)
            self.assertTrue(area.contains(self.win.geometry()))
            self.assertLess(self.win.property("zoom"), 100)
            old = create_desktop(self.app.engine, {"x": -1170, "y": 20, "zoom": 110, "shade": "invalid"},
                                 self.win.property("view"))
            self.assertFalse(old.property("autoPlace"))
            self.assertEqual((old.x(), old.y(), old.property("zoom")), (-1170, 20, 110))
            self.assertEqual(old.property("shade"), -1)

    def test_short_filter_shrinks_without_losing_footer(self):
        area = self.win.screen().availableGeometry()
        height = self.win.height()
        self.click("desktop-urgent")
        self.assertLess(self.win.height(), height)
        self.win.setY(area.bottom() + 1 - self.win.height())
        self.click("desktop-all")
        self.assertEqual(self.win.height(), height)
        self.assertTrue(area.contains(self.win.geometry()))

    def test_switch_from_settings_and_tray(self):
        from PySide6.QtTest import QSignalSpy

        from assistant.ui.detail import load_settings
        details = self.app.detail_win
        self.click("desktop-settings")
        self.assertTrue(details.isVisible())
        self.assertFalse(self.win.isVisible())
        self.click("mode-floating", details)
        self.click("save-settings", details)
        self.assertEqual(load_settings()["display_mode"], "floating")
        self.assertFalse(self.app.widget.isVisible())
        self.assertTrue(QSignalSpy(details.visibleChanged).wait(2000))
        self.assertFalse(details.isVisible())
        self.assertTrue(self.app.floating_win.isVisible())
        self.assertFalse(self.app.display_action.isChecked())
        self.app.display_action.trigger()
        self.assertIs(self.app.widget, self.win)
        self.assertFalse(self.app.floating_win.isVisible())
        self.assertTrue(self.win.isVisible())
        self.assertTrue(self.item("mode-desktop", details).property("chosen"))
        self.assertEqual(load_settings()["display_mode"], "desktop")

    def test_manual_todo_form_completion_and_bulk_restore(self):
        from datetime import timedelta

        from PySide6.QtCore import QMetaObject
        from PySide6.QtTest import QTest

        app = self.app
        details = app.detail_win
        was_visible = details.isVisible()

        def press(name):
            button = self.item(name, details)
            self.assertTrue(button.isVisible())
            self.assertTrue(QMetaObject.invokeMethod(button, "clicked"))
            app.qapp.processEvents()

        with tempfile.TemporaryDirectory() as directory:
            store = Store(str(Path(directory) / "store.json"))
            store.set_deadlines([{"course": "示例课", "title": "过期作业",
                                  "deadline_dt": datetime.now() - timedelta(days=1)}])
            with patch.object(app, "store", store), patch.object(app.detail_bridge, "_refresh_hw_cb"):
                try:
                    app.show_detail("待办")
                    QTest.qWait(350)
                    press("todo-new")
                    title = self.item("todo-title", details)
                    deadline = self.item("todo-deadline", details)
                    press("todo-save")
                    self.assertIn("标题必填", self.item("todo-form-hint", details).property("text"))
                    title.setProperty("text", "<b>个人待办</b>")
                    deadline.setProperty("text", "错误时间")
                    press("todo-save")
                    self.assertIn("YYYY-MM-DD", self.item("todo-form-hint", details).property("text"))
                    deadline.setProperty("text", (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"))
                    press("todo-save")
                    self.assertFalse(self.item("todo-form", details).isVisible())
                    todo_id = store.custom_todos()[0]["id"]
                    self.assertEqual(app.bridge.ddlRows[0]["todoId"], todo_id)
                    self.assertEqual(app._desktop_view(False)["items"][0]["todoId"], todo_id)
                    press("todo-toggle-" + todo_id)
                    self.assertTrue(store.custom_todos()[0]["done"])
                    self.assertNotIn("todoId", app.bridge.ddlRows[0])
                    press("todo-completed")
                    press("todo-toggle-" + todo_id)
                    self.assertFalse(store.custom_todos()[0]["done"])
                    press("todo-delete-" + todo_id)
                    self.assertFalse(store.custom_todos())
                    press("hide-expired-homework")
                    self.assertFalse(app.detail_bridge.board["items"])
                    self.assertEqual(app.detail_bridge.hwIgnored, 1)
                    self.assertTrue(self.item("todo-restore", details).isVisible())
                    app.detail_bridge.unignoreAll()
                    self.assertEqual(app.detail_bridge.board["expiredHomework"], 1)
                finally:
                    app.detail_bridge.set_refreshing(False)
                    if not was_visible:
                        details.hide()
        app._refresh_ddl()

    def test_9010_settings_form_and_timer(self):
        from PySide6.QtGui import QImage, QKeyEvent
        from PySide6.QtTest import QTest
        from PySide6.QtCore import QEvent, QUrl, Qt
        import time
        app = self.app
        bridge = app.learning_account

        def wait_worker():
            for _ in range(100):
                time.sleep(0.01)
                app.qapp.processEvents()
                if not bridge.state["busy"]:
                    return
            self.fail("后台验证超时")

        original = app.worker.account.state()
        window = app.detail_win
        app.timer.start()
        app.store.set_antispider_paused(True)
        app.worker.account_state.emit(dict(original, paused=True))
        QTest.qWait(30)
        self.assertFalse(app.timer.isActive())
        app.show_detail("设置")
        QTest.qWait(250)
        scroll = self.item("settings-scroll", window)
        try:
            self.assertAlmostEqual(scroll.property("contentY"), self.item("learning-account-card", window).y() - 8, delta=1)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "sample.png"
                image = QImage(100, 32, QImage.Format_RGB32)
                image.fill(0xFFFFFF)
                self.assertTrue(image.save(str(path)))
                with patch.object(app.worker.account, "fetch_captcha", return_value=QUrl.fromLocalFile(str(path)).toString()), \
                        patch.object(app.worker.account, "verify_captcha", return_value=False) as verify:
                    self.click("learning-captcha-fetch", window)
                    wait_worker()
                    self.assertTrue(self.item("learning-captcha-image", window).isVisible())
                    code = self.item("learning-captcha-code", window)
                    QTest.qWait(40)
                    self.assertTrue(code.hasActiveFocus())
                    for char in "aB3k":
                        modifiers = Qt.ShiftModifier if char.isupper() else Qt.NoModifier
                        event = QKeyEvent(QEvent.KeyPress, ord(char.upper()), modifiers, char)
                        app.qapp.sendEvent(window, event)
                    self.assertEqual(code.property("text"), "aB3k")
                    self.click("learning-captcha-submit", window)
                    wait_worker()
                    verify.assert_called_once_with("aB3k")
                    self.assertFalse(code.property("text"))
                    self.assertFalse(bridge.state["captcha"])
                    self.assertTrue(bridge.state["paused"])
        finally:
            app.store.set_antispider_paused(False)
            app.worker.account_state.emit(original)
            QTest.qWait(30)
            self.assertTrue(app.timer.isActive())
            app.timer.stop()
            window.requestClose()
            QTest.qWait(220)

    def test_learning_account_form_clears_password_and_confirms_logout(self):
        from PySide6.QtTest import QTest

        app = self.app
        bridge = app.learning_account
        original = bridge.state
        win = app.detail_win
        self.app.show_detail("设置")
        QTest.qWait(240)
        scroll = self.item("settings-scroll", win)
        old_y = scroll.property("contentY")
        state = dict(loggedIn=False, checking=False, phone="", usesEnv=False,
                     envAvailable=False, message="", hasLocal=False)
        posted, exited = [], []
        bridge.login_requested.disconnect(app.worker.login_account)
        bridge.logout_requested.disconnect(app.worker.logout_account)
        bridge.login_requested.connect(lambda *args: posted.append(args))
        bridge.logout_requested.connect(lambda: exited.append(True))
        try:
            bridge.finish(state, True, "")
            scroll.setProperty("contentY", self.item("learning-account-card", win).y() - 8)
            self.app.qapp.processEvents()
            self.assertEqual(self.item("learning-account-status", win).property("text"), "未登录")
            self.click("learning-account-open", win)
            self.item("learning-phone", win).setProperty("text", "13800001234")
            password = self.item("learning-password", win)
            password.setProperty("text", "fake-pass")
            QTest.qWait(50)
            self.click("learning-login", win)
            self.assertEqual(password.property("text"), "")
            self.assertEqual(posted, [("13800001234", "fake-pass", False)])
            bridge.finish(dict(state, loggedIn=True, usesEnv=True, envAvailable=True,
                               phone="138****1234", hasLocal=True), True, "")
            self.assertEqual(self.item("learning-account-status", win).property("text"), "已登录 · 138****1234")
            self.assertIn("不会改动系统环境变量", self.item("learning-account-env", win).property("text"))
            self.assertFalse(password.isVisible())
            QTest.qWait(50)
            self.click("learning-account-exit", win)
            self.assertFalse(exited)
            self.assertEqual(self.item("learning-account-exit", win).property("text"), "确认退出")
            self.click("learning-account-exit", win)
            self.assertEqual(exited, [True])
        finally:
            bridge.login_requested.disconnect()
            bridge.logout_requested.disconnect()
            bridge.login_requested.connect(app.worker.login_account)
            bridge.logout_requested.connect(app.worker.logout_account)
            bridge._update(**original)
            scroll.setProperty("contentY", old_y)
            win.hide()

    def test_learning_account_login_is_serialized_with_scan(self):
        import threading
        import requests
        from PySide6.QtCore import QThread
        from PySide6.QtTest import QTest

        from assistant.app import ScanWorker
        from assistant.learning_account import LearningAccount
        from assistant.ui.learning_account import LearningAccountBridge
        from assistant.watcher import Watcher
        from xuexitong_mcp.storage import write_private

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            store = Store(str(root / "store.json"))
            write_private(root / "session_cookies.json", {"_uid": "old-test-cookie"})
            account = LearningAccount(root, store)
            bridge = LearningAccountBridge()
            worker = ScanWorker(None, store, Mock(), {}, account=account)
            thread = QThread()
            worker.moveToThread(thread)
            thread.started.connect(worker.restore_account)
            bridge.login_requested.connect(worker.login_account)
            worker.account_state.connect(bridge.sync_state)
            worker.account_done.connect(bridge.finish)
            events = []
            started = threading.Event()
            release = threading.Event()
            finished = threading.Event()
            ui_id = threading.get_ident()

            def scan(watcher, **_kwargs):
                current = watcher.client.session.cookies.get("_uid")
                events.append(("scan", current, threading.get_ident()))
                if current == "old-test-cookie":
                    started.set()
                    release.wait(timeout=3)
                    events.append(("scan end", current, threading.get_ident()))
                else:
                    finished.set()
                return []

            def post(session, *_args, **_kwargs):
                events.append(("login", session.cookies.get("_uid"), threading.get_ident()))
                session.cookies.set("_uid", "new-test-cookie", domain=".chaoxing.com")
                return Mock(json=lambda: {"status": True}, status_code=200, text='{"status":true}',
                            url="https://passport2.chaoxing.com/fanyalogin", headers={})

            with patch.object(Watcher, "scan_once", autospec=True, side_effect=scan), \
                    patch.object(requests.Session, "post", autospec=True, side_effect=post), \
                    patch.object(requests.Session, "get", return_value=Mock(
                        status_code=200, url="https://i.chaoxing.com/base", text="示例", headers={})):
                thread.start()
                try:
                    for _ in range(100):
                        if bridge.state["ready"]:
                            break
                        QTest.qWait(10)
                    self.assertTrue(bridge.state["ready"])
                    worker.trigger.emit(False)
                    self.assertTrue(started.wait(timeout=2))
                    bridge.login("13800001234", "fake-pass", False)
                    QTest.qWait(30)
                    self.assertTrue(bridge.state["busy"])
                    self.assertEqual([event[0] for event in events], ["scan"])
                    release.set()
                    self.assertTrue(finished.wait(timeout=2))
                    for _ in range(100):
                        if bridge.state["loggedIn"]:
                            break
                        QTest.qWait(10)
                    self.assertTrue(bridge.state["loggedIn"])
                    self.assertEqual([(step, cookie) for step, cookie, _ in events], [
                        ("scan", "old-test-cookie"), ("scan end", "old-test-cookie"),
                        ("login", None), ("scan", "new-test-cookie")])
                    worker_ids = {ident for _, _, ident in events}
                    self.assertEqual(len(worker_ids), 1)
                    self.assertNotIn(ui_id, worker_ids)
                finally:
                    release.set()
                    thread.quit()
                    self.assertTrue(thread.wait(5000))

    def test_shu_settings_has_atrust_guide_and_offline_import(self):
        from PySide6.QtTest import QTest

        from assistant.ui import detail

        with patch.object(detail, "read_private", return_value={"shu_allow_expired_webvpn": True}):
            self.assertNotIn("shu_allow_expired_webvpn", detail.load_settings())
        details = self.app.detail_win
        was_visible = details.isVisible()
        self.app.show_detail("设置")
        QTest.qWait(240)
        scroll = self.item("settings-scroll", details)
        original_y = scroll.property("contentY")
        try:
            scroll.setProperty("contentY", self.item("shu-card", details).y() - 8)
            self.app.qapp.processEvents()
            self.assertIn("校外先连接学校 aTrust VPN", self.item("shu-network-guide", details).property("text"))
            self.assertTrue(self.item("shu-atrust", details).isVisible())
            self.assertTrue(self.item("shu-file", details).isVisible())
            with self.assertRaises(AssertionError):
                self.item("shu-webvpn-compatibility", details)
        finally:
            scroll.setProperty("contentY", original_y)
            if not was_visible:
                details.hide()
            self.app.qapp.processEvents()

    def test_shu_import_preview_refresh_and_remove(self):
        from PySide6.QtTest import QSignalSpy, QTest

        app = self.app
        details = app.detail_win
        source = app.store.get_schedule()
        deadlines = app.store.get_deadlines()
        today = datetime.now().date()
        monday = (today - timedelta(days=today.weekday())).isoformat()
        rows = [{"kcmc": "教务课表示例", "weekday_num": day, "period_simple": "2", "weeks": "1-16周"}
                for day in range(1, 8)]
        raw = json.dumps({"success": True, "courses": rows}).encode()
        self.click("desktop-settings")
        # 详情窗有 200 ms 入场缩放，等坐标稳定后再把卡片滚进可视区。
        QTest.qWait(240)
        scroll = self.item("settings-scroll", details)
        scroll.setProperty("contentY", self.item("shu-card", details).y() - 8)
        QTest.qWait(40)
        try:
            with tempfile.TemporaryDirectory() as folder:
                file = Path(folder) / "demo.json"
                file.write_bytes(raw)
                with patch("assistant.ui.shu.QFileDialog.getOpenFileName", return_value=(str(file), "")):
                    self.click("shu-file", details)
                for _ in range(100):
                    if not app.shu.state["busy"]:
                        break
                    QTest.qWait(10)
            QTest.qWait(50)  # 预览取代导入按钮，等待 Column 更新位置。
            self.assertEqual(app.shu.state["count"], 1)
            self.assertFalse(app.store.shu_terms())
            self.assertEqual(self.item("shu-weeks", details).property("text"), "16")
            self.click("shu-confirm", details)
            for _ in range(100):
                if not app.shu.state["busy"]:
                    break
                QTest.qWait(10)
            QTest.qWait(50)
            self.assertTrue(self.item("shu-error", details).isVisible())
            self.assertFalse(app.store.shu_terms())
            self.item("shu-monday", details).setProperty("text", monday)
            app._week_offset = 3
            self.click("shu-confirm", details)
            for _ in range(100):
                if not app.shu.state["busy"]:
                    break
                QTest.qWait(10)
            QTest.qWait(50)
            self.assertIn("教务", self.item("shu-source", details).property("text"))
            self.assertEqual(app._week_offset, 0)
            self.assertEqual(app._latest_snapshot["rows"][0]["name"], "教务课表示例")
            self.assertEqual(app.worker._today_rows()[0]["name"], "教务课表示例")
            self.assertEqual(app.bridge.grid["blocks"][0]["name"], "教务课表示例")
            self.assertEqual(app.store.get_schedule(), source)
            self.assertEqual(app.store.get_deadlines(), deadlines)
            from assistant.shu import ScheduleError
            with patch.object(app.shu.client, "sync", side_effect=ScheduleError("教务暂时不可用")) as read:
                self.click("shu-sync", details)
                for _ in range(100):
                    if not app.shu.state["busy"]:
                        break
                    QTest.qWait(10)
                read.assert_called_once_with("", "", exams_only=False)
                self.assertTrue(app.shu.state["error"])
                self.assertTrue(app.shu.state["active"])
            QTest.qWait(50)
            self.click("shu-remove-" + monday, details)
            self.click("shu-remove-" + monday, details)
            for _ in range(100):
                if not app.shu.state["busy"]:
                    break
                QTest.qWait(10)
            self.assertFalse(app.store.shu_terms())
            self.assertIn("学习通", self.item("shu-source", details).property("text"))
            self.assertEqual(app.store.get_display_schedule(), source)
        finally:
            scroll.setProperty("contentY", 0.0)
            app.shu.cancel()
            app.shu.remove(monday)
            details.requestClose()
            self.assertTrue(QSignalSpy(details.visibleChanged).wait(2000))

    def test_scroll_survives_minute_update(self):
        tasks = self.item("desktop-list")
        board = task_view(self.app.store, NOW)
        board["items"] = [dict(board["items"][0], title=f"第 {i} 章") for i in range(16)]
        board.update(total=16, urgent=16)
        self.app.detail_bridge.set_board(board)
        self.app.qapp.processEvents()
        tasks.setProperty("contentY", 325.0)
        self.app.qapp.processEvents()
        self.assertAlmostEqual(tasks.property("contentY"), 325)
        updated = [dict(row, remainText="1 小时 59 分") for row in board["items"]]
        self.app.detail_bridge.set_board(dict(board, items=updated))
        self.app.qapp.processEvents()
        self.assertAlmostEqual(tasks.property("contentY"), 325)
        self.click("desktop-urgent")
        self.assertAlmostEqual(tasks.property("contentY"), 0)

    def test_tray_save_error_keeps_current_window(self):
        from assistant.ui.detail import load_settings
        with patch("assistant.app.save_settings", side_effect=OSError("disk full")), \
                self.assertLogs("app", level="ERROR"):
            self.app.display_action.trigger()
        self.assertIs(self.app.widget, self.win)
        self.assertTrue(self.win.isVisible())
        self.assertTrue(self.app.display_action.isChecked())
        self.assertEqual(load_settings()["display_mode"], "desktop")


if __name__ == "__main__":
    unittest.main()
