"""组件移动使用 Qt 鼠标事件的整数屏幕坐标。"""
from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication


def bounded_position(position, size, area, *, snap=0):
    """将整数坐标裁剪至当前屏幕的工作区，并可吸附到附近边缘。"""
    def axis(value, start, length, extent):
        end = start + max(0, length - extent)
        value = max(start, min(value, end))
        if value - start <= snap:
            return start
        if end - value <= snap:
            return end
        return value

    return QPoint(axis(position.x(), area.x(), area.width(), size.width()),
                  axis(position.y(), area.y(), area.height(), size.height()))


def screen_for(window, point):
    return (QGuiApplication.screenAt(point)
            or QGuiApplication.screenAt(window.geometry().center())
            or window.screen() or QGuiApplication.primaryScreen())


class WindowMotion(QObject):
    """将一次手势的指针位移投影到固定的窗口起点。"""

    def __init__(self, window, *, snap=0):
        super().__init__(window)
        self.window = window
        self.snap = snap
        self.pointer = QPoint()
        self.anchor = None
        self.pending = None
        self.moved = False
        self.resizing = False
        self.timer = QTimer(self, interval=16, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._move_window)
        window.installEventFilter(self)

    @property
    def active(self):
        return self.anchor is not None

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress,
                            QEvent.Type.MouseButtonRelease):
            self.pointer = event.globalPosition().toPoint()
        return False

    @Slot()
    def begin(self):
        self.anchor = QPoint(self.pointer)
        self.origin = self.window.position()
        self.moved = False
        self.resizing = False
        self.pending = None

    @Slot()
    def begin_resize(self):
        self.begin()
        self.resizing = True
        self.initial_zoom = self.window.property("zoom")

    @Slot()
    def update(self):
        if not self.active:
            return
        delta = self.pointer - self.anchor
        if not self.moved and delta.manhattanLength() < QGuiApplication.styleHints().startDragDistance():
            return
        self.moved = True
        if not self.resizing:
            self.pending = self.origin + delta
            if not self.timer.isActive():
                self.timer.start()

    def _move_window(self):
        if self.pending is not None:
            if self.window.position() != self.pending:
                self.window.setPosition(self.pending)
            self.pending = None

    @Slot(result=bool)
    def finish(self):
        if not self.active:
            return False
        self.timer.stop()
        delta = self.pointer - self.anchor
        self.anchor = None
        self.pending = None
        if not self.moved and delta.manhattanLength() < QGuiApplication.styleHints().startDragDistance():
            return False
        if self.resizing:
            # 松开时只重建一次透明窗口的缓冲区。
            steps = delta.x() * 100 / self.window.property("panelWidth")
            zoom = max(80, min(140, self.initial_zoom + round(steps)))
            self.window.setProperty("zoom", zoom)
        else:
            area = screen_for(self.window, self.pointer).availableGeometry()
            position = bounded_position(self.origin + delta, self.window.size(), area, snap=self.snap)
            if self.window.position() != position:
                self.window.setPosition(position)
        return True

    @Slot(int)
    def fit_height(self, height):
        """展开前一次性腾出空间，避免在高度动画期间移动窗口。"""
        area = screen_for(self.window, self.window.geometry().center()).availableGeometry()
        position = bounded_position(self.window.position(), QSize(self.window.width(), height), area)
        if self.window.position() != position:
            self.window.setPosition(position)


def place_floating(window, saved):
    """恢复仍在屏幕内的旧坐标，也支持负坐标副屏。"""
    point = QPoint(*saved) if saved else None
    screen = QGuiApplication.screenAt(point) if point is not None else None
    if screen is None:
        screen = QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        point = QPoint(area.right() + 1 - window.width() - 40, area.y() + 80)
    window.setPosition(bounded_position(point, window.size(), screen.availableGeometry()))
