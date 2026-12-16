"""桌面卡片的窗口生命周期和屏幕坐标，使用 Qt 逻辑像素，支持负坐标副屏。"""
from functools import partial
from pathlib import Path

from PySide6.QtCore import QPoint, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow

from assistant.ui.shell_window import ShellWindow
from assistant.ui.wallpaper import wallpaper_shade
from assistant.ui.window_motion import WindowMotion


def refresh_shade(window: QQuickWindow) -> None:
    if window.property("shade") != -1:
        return
    screen = QGuiApplication.screenAt(window.geometry().center()) or window.screen()
    area = screen.geometry()
    region = window.geometry().translated(-area.topLeft())
    window.setProperty("autoShade", wallpaper_shade(area.size(), region))


def fit_desktop(window: QQuickWindow, *, default_position=False) -> None:
    screen = QGuiApplication.screenAt(window.geometry().center())
    if not screen or default_position:
        screen = QGuiApplication.primaryScreen()
    area = screen.availableGeometry()
    # 始终按展开尺寸计算缩放上限，避免折叠后放大到无法完整展开。
    width, height = window.property("panelWidth"), window.property("panelHeight")
    maximum = min(140, area.width() * 100 // width, area.height() * 100 // height)
    anchored = window.property("autoPlace")
    # 默认留出中间的画面主体，窄屏先缩放再收窄右侧留白。
    wanted = min(100, round(area.width() * 26 / width)) if anchored else window.property("zoom")
    zoom = min(maximum, max(80, wanted))
    window.setProperty("zoom", zoom)
    right = area.x() + area.width() - window.width()
    bottom = area.y() + area.height() - window.height()
    margin = max(16, min(round(area.width() * .045), round(area.width() * .30) - window.width()))
    x = right - margin if anchored else window.x()
    # 折叠及隐私切换时固定钟面，避免鼠标下的操作按钮跑掉。
    y = area.y() + (area.height() - round(height * zoom / 100)) // 3 if anchored else window.y()
    window.setPosition(max(area.x(), min(x, right)), max(area.y(), min(y, bottom)))
    refresh_shade(window)


def create_desktop(engine: QQmlApplicationEngine, layout: dict, view: dict) -> QQuickWindow:
    path = Path(__file__).with_name("qml") / "Desktop.qml"
    zoom = layout.get("zoom", 100)
    shade = layout.get("shade", -1)
    x, y = layout.get("x"), layout.get("y")
    saved = all(type(v) is int and abs(v) < 100000 for v in (x, y))
    context = engine.rootContext()
    props = {"view": view, "widgetBridge": context.contextProperty("Bridge"),
             "detailBridge": context.contextProperty("DBridge"),
             "folded": layout.get("folded") is True,
             "privateMode": layout.get("private") is True,
             "autoPlace": not saved or layout.get("auto_place") is True,
             "shade": shade if type(shade) is int and 0 <= shade <= 100 else -1,
             "zoom": max(80, min(140, zoom)) if type(zoom) is int else 100}
    before = len(engine.rootObjects())
    engine.setInitialProperties(props)
    try:
        engine.load(QUrl.fromLocalFile(str(path)))
    finally:
        engine.setInitialProperties({})
    if len(engine.rootObjects()) == before:
        raise RuntimeError("桌面组件加载失败")
    window = engine.rootObjects()[-1]
    if saved:
        window.setPosition(QPoint(x, y))
    fit_desktop(window, default_position=not saved)
    motion = WindowMotion(window)
    window.setProperty("motion", motion)
    window.shell = ShellWindow(window, desktop=True)
    window.refitRequested.connect(partial(_refit_after_content_change, window, motion))
    return window


def _refit_after_content_change(window, motion) -> None:
    if not motion.active:
        fit_desktop(window)
