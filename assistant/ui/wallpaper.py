"""从 Windows 静态壁纸的缩略图估算底色强度。只读本机文件，不截屏。"""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QGuiApplication, QImage, QImageReader, qGray

FALLBACK_SHADE = 32


@lru_cache(maxsize=1)
def thumbnail(path: Path, modified_ns: int) -> QImage:
    # 修改时间是缓存键的一部分。只缓存缩略图，拖动和分钟心跳不重复解码原图。
    reader = QImageReader(str(path))
    if bytes(reader.format()).lower() not in (b"jpeg", b"png", b"bmp", b"webp"):
        return QImage()
    size = reader.size()
    if size.isEmpty():
        return QImage()
    reader.setAutoTransform(True)
    if max(size.width(), size.height()) > 240:
        reader.setScaledSize(size * (240 / max(size.width(), size.height())))
    return reader.read()


def _shade(light: int) -> int:
    # 底色灰度约 24。让亮部叠加后的灰度接近 68，暗壁纸只需很薄一层。
    if light <= 68:
        return 14
    return max(14, round(100 * (light - 68) / (light - 24)))


def region_shade(image: QImage, screen: QSize, panel: QRect) -> int:
    """按居中填充映射屏幕内的组件区域。panel 是相对当前屏幕的逻辑坐标。"""
    if image.isNull() or screen.isEmpty() or panel.isEmpty():
        return FALLBACK_SHADE
    ratio = min(image.width() / screen.width(), image.height() / screen.height())
    x = (image.width() - screen.width() * ratio) / 2 + panel.x() * ratio
    y = (image.height() - screen.height() * ratio) / 2 + panel.y() * ratio
    rect = QRect(round(x), round(y), max(1, round(panel.width() * ratio)),
                 max(1, round(panel.height() * ratio))).intersected(image.rect())
    if rect.isEmpty():
        return FALLBACK_SHADE
    levels = sorted(qGray(image.pixel(i, j)) for j in range(rect.top(), rect.bottom() + 1)
                    for i in range(rect.left(), rect.right() + 1))
    # 取亮度的第 97 百分位，忽略星点等零散高光。
    return _shade(levels[int(len(levels) * 0.97)])


def wallpaper_shade(screen: QSize, panel: QRect) -> int:
    if QGuiApplication.platformName() != "windows":
        return FALLBACK_SHADE
    import win32api
    import win32con
    import win32file
    import win32gui
    try:
        filename = win32gui.SystemParametersInfo(win32con.SPI_GETDESKWALLPAPER)
        if not filename:
            rgb = win32api.GetSysColor(win32con.COLOR_BACKGROUND)
            return max(FALLBACK_SHADE, _shade(qGray(rgb & 255, (rgb >> 8) & 255, rgb >> 16)))
        path = Path(filename)
        if (not path.is_absolute() or len(path.drive) != 2
                or win32file.GetDriveType(path.anchor) != win32file.DRIVE_FIXED):
            return FALLBACK_SHADE
        return region_shade(thumbnail(path, path.stat().st_mtime_ns), screen, panel)
    except (OSError, win32gui.error, ValueError):
        return FALLBACK_SHADE
