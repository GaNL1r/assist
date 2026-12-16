"""窗口层回归，不改变真实 Windows 桌面状态。"""
import unittest
from unittest.mock import Mock, call, patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize

from assistant.ui import shell_window as shell
from assistant.ui import window_motion as motion


class ShellWindowTests(unittest.TestCase):
    def test_find_icon_host_skips_unrelated_windows_and_handles_restart(self):
        gui = Mock()
        gui.EnumWindows.side_effect = lambda visit, _: [visit(hwnd, None) for hwnd in (10, 20, 30, 40)]
        gui.GetClassName.side_effect = [OSError(), "Unrelated", "Progman", "WorkerW"]
        gui.FindWindowEx.side_effect = [OSError(), 41]
        self.assertEqual(shell.find_desktop_host(gui, Mock(return_value=0)), 40)
        self.assertEqual(gui.FindWindowEx.call_args_list,
                         [call(30, 0, "SHELLDLL_DefView", None), call(40, 0, "SHELLDLL_DefView", None)])

    def test_nested_icon_host_uses_top_level_shell(self):
        gui = Mock()
        gui.GetClassName.return_value = "Progman"
        root = Mock(return_value=32)
        self.assertEqual(shell.find_desktop_host(gui, root), 32)
        gui.GetClassName.return_value = "Unrelated"
        self.assertEqual(shell.find_desktop_host(gui, root), 0)

    def test_binding_sets_owner_not_parent_and_skips_stale_handles(self):
        gui = Mock()
        gui.GetWindow.return_value = 0
        layered = 0x80000
        gui.GetWindowLong.return_value = layered | shell.WS_EX_APPWINDOW
        set_native = Mock()
        with patch.object(shell, "_set_long", return_value=True) as set_long:
            self.assertTrue(shell.bind_desktop_owner(gui, set_native, 20, 30))
            self.assertEqual(set_long.call_args_list, [
                call(set_native, 20, shell.GWL_EXSTYLE, layered | shell.WS_EX_TOOLWINDOW | shell.WS_EX_NOACTIVATE),
                call(set_native, 20, shell.GWLP_HWNDPARENT, 30),
            ])
            set_long.reset_mock()
            gui.IsWindow.side_effect = [True, False]
            self.assertFalse(shell.bind_desktop_owner(gui, set_native, 20, 30))
            set_long.assert_not_called()
            gui.SetParent.assert_not_called()

    def test_already_bound_does_not_touch_native_style_or_owner(self):
        gui = Mock()
        gui.GetWindow.return_value = 30
        gui.GetWindowLong.return_value = shell.WS_EX_TOOLWINDOW | shell.WS_EX_NOACTIVATE
        with patch.object(shell, "_set_long") as set_long:
            self.assertTrue(shell.bind_desktop_owner(gui, Mock(), 20, 30))
            set_long.assert_not_called()

    def test_native_setter_checks_last_error_for_zero_old_value(self):
        setter = Mock(return_value=0)
        with patch.object(shell.ctypes, "set_last_error", create=True) as clear, \
                patch.object(shell.ctypes, "get_last_error", create=True, side_effect=[0, 1400]):
            self.assertTrue(shell._set_long(setter, 20, shell.GWLP_HWNDPARENT, 30))
            self.assertFalse(shell._set_long(setter, 20, shell.GWLP_HWNDPARENT, 30))
        self.assertEqual(clear.call_args_list, [call(0), call(0)])

    def test_non_windows_and_offscreen_skip_native_api(self):
        with patch.object(shell.sys, "platform", "linux"), \
                patch.object(shell.QGuiApplication, "platformName") as platform:
            self.assertIsNone(shell._win32())
            platform.assert_not_called()
        with patch.object(shell.sys, "platform", "win32"), \
                patch.object(shell.QGuiApplication, "platformName", return_value="offscreen"):
            self.assertIsNone(shell._win32())

    def test_iconic_window_recovers_with_no_activation_only_while_visible(self):
        controller = Mock()
        controller.desktop = False
        controller.window.winId.return_value = 55
        gui = Mock()
        controller.api = (gui, Mock(), Mock())
        gui.IsIconic.return_value = True
        controller.window.isVisible.side_effect = [True, False]
        shell.ShellWindow.ensure(controller)
        shell.ShellWindow.ensure(controller)
        gui.ShowWindow.assert_called_once_with(55, shell.SW_SHOWNOACTIVATE)


class WindowGeometryTests(unittest.TestCase):
    def test_snap_and_clip_use_the_selected_screen_origin(self):
        screen = QRect(-1920, -120, 1920, 1040)
        size = QSize(360, 540)
        self.assertEqual(motion.bounded_position(QPoint(-1910, -118), size, screen, snap=24),
                         QPoint(-1920, -120))
        self.assertEqual(motion.bounded_position(QPoint(-370, 395), size, screen, snap=24),
                         QPoint(-360, 380))
        self.assertEqual(motion.bounded_position(QPoint(-1013, 23), size, screen, snap=24),
                         QPoint(-1013, 23))

    def test_oversized_window_starts_at_work_area_origin(self):
        self.assertEqual(motion.bounded_position(QPoint(50, 70), QSize(900, 900), QRect(12, 20, 800, 600)),
                         QPoint(12, 20))


class WindowMotionTests(unittest.TestCase):
    def setUp(self):
        self.controller = Mock()
        self.controller.anchor = None
        self.controller.pointer = QPoint(-800, 90)
        self.controller.window.position.return_value = QPoint(-900, 20)
        self.controller.window.size.return_value = QSize(360, 540)
        self.controller.timer.isActive.side_effect = [False, True]
        self.controller.begin.side_effect = lambda: motion.WindowMotion.begin(self.controller)
        hints = patch.object(motion.QGuiApplication, "styleHints")
        self.addCleanup(hints.stop)
        hints.start().return_value.startDragDistance.return_value = 10
        screen = patch.object(motion, "screen_for")
        self.addCleanup(screen.stop)
        screen.start().return_value.availableGeometry.return_value = QRect(-1920, -120, 1920, 1040)
        self.controller.snap = 24

    def test_move_events_coalesce_and_release_uses_latest_global_position(self):
        c = self.controller
        c.begin()
        for cursor in (QPoint(-780, 110), QPoint(-760, 130)):
            c.pointer = cursor
            motion.WindowMotion.update(c)
        c.timer.start.assert_called_once()
        c.window.setPosition.assert_not_called()
        motion.WindowMotion._move_window(c)
        c.window.setPosition.assert_called_once_with(QPoint(-860, 60))
        c.window.position.return_value = QPoint(-860, 60)
        release = Mock()
        release.type.return_value = QEvent.Type.MouseButtonRelease
        release.globalPosition.return_value = QPointF(-745.3, 140.2)
        self.assertFalse(motion.WindowMotion.eventFilter(c, c.window, release))
        self.assertTrue(motion.WindowMotion.finish(c))
        self.assertEqual(c.window.setPosition.call_args_list, [call(QPoint(-860, 60)), call(QPoint(-845, 70))])
        c.timer.stop.assert_called_once()
        self.assertIsNone(c.anchor)
        self.assertIsNone(c.pending)

    def test_click_below_drag_threshold_does_not_reposition(self):
        c = self.controller
        c.begin()
        c.pointer += QPoint(2, 3)
        motion.WindowMotion.update(c)
        self.assertFalse(motion.WindowMotion.finish(c))
        c.timer.start.assert_not_called()
        c.window.setPosition.assert_not_called()

    def test_resize_changes_zoom_once_on_release(self):
        c = self.controller
        c.window.property.side_effect = {"zoom": 100, "panelWidth": 390}.__getitem__
        motion.WindowMotion.begin_resize(c)
        c.pointer += QPoint(78, 0)
        motion.WindowMotion.update(c)
        c.window.setProperty.assert_not_called()
        c.window.setPosition.assert_not_called()
        c.timer.start.assert_not_called()
        self.assertTrue(motion.WindowMotion.finish(c))
        c.window.setProperty.assert_called_once_with("zoom", 120)
        c.window.setPosition.assert_not_called()
