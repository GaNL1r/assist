"""Windows 双击入口。仅依赖标准库，桌面助手始终在项目虚拟环境里运行。"""
import subprocess
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    python = root / ".venv" / "Scripts" / "python.exe"
    try:
        # 部分 uv 环境的 pythonw.exe 也是控制台程序。显式禁用控制台，
        # 同时断开标准流，避免启动终端随常驻进程一直保留。
        subprocess.Popen(
            [str(python), "-m", "assistant.app"],
            cwd=root,
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, f"无法启动助手，请检查项目的 .venv 虚拟环境。\n{error}", "学习通小助手", 0x10
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
