"""设置存取与开机自启助手（详情窗本体已迁 QML：DetailWindow.qml）。"""
import os
import sys
import winreg
from pathlib import Path

from assistant.paths import ROOT
from xuexitong_mcp.storage import read_private, write_private

APP_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_FILE = os.path.join(ROOT, "settings.json")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "XuexitongAssistant"

DEFAULTS = {"theme": "light", "scan_interval_min": 30, "display_mode": "floating",
            "dnd": "23:00-07:30", "toast_enabled": True,
            "email_enabled": False, "autostart": False,
            "smtp_host": "", "smtp_user": "", "smtp_pass": "",
            "smtp_port": 465, "smtp_ssl": True, "email_to": ""}


def load_settings() -> dict:
    d = dict(DEFAULTS)
    d.update(read_private(SETTINGS_FILE))
    d.pop("shu_allow_expired_webvpn", None)  # 忽略旧版的网关证书设置。
    return d


def save_settings(d: dict) -> None:
    write_private(SETTINGS_FILE, d)


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, APP_REG_NAME)[0])
    except OSError:
        return False


def set_autostart(on: bool, exe: str = "") -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            if on:
                # 基础解释器的 GUI 入口只负责运行启动脚本，规避 uv 的控制台跳板。
                pw = Path(sys.base_prefix) / "pythonw.exe"
                launcher = APP_ROOT / "学习通小助手.pyw"
                if exe:
                    val = exe
                elif pw.is_file() and launcher.is_file():
                    val = f'"{pw}" -I -S "{launcher}"'
                else:
                    val = f'"{os.path.join(APP_ROOT, "学习通小助手.bat")}"'
                winreg.SetValueEx(k, APP_REG_NAME, 0, winreg.REG_SZ, val)
            else:
                try:
                    winreg.DeleteValue(k, APP_REG_NAME)
                except OSError:
                    pass
    except OSError:
        pass
