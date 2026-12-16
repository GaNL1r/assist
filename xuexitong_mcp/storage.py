"""用户私有 JSON。Windows 只写 DPAPI 密文，迁移失败保留原文件。"""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from pathlib import Path


class StorageError(RuntimeError):
    """只报告文件名和处理建议，避免异常信息带出用户数据。"""


WINDOWS = sys.platform == "win32"
_FORMAT = "assist.dpapi.current-user.v1"
_UI_FORBIDDEN = 1


def data_root() -> Path:
    """所有入口共用相同的用户目录，显式 XXT_HOME 优先。"""
    if root := os.environ.get("XXT_HOME"):
        return Path(root).expanduser()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    pkg = Path(__file__).resolve().parent
    # MCP 的工作目录由外部客户端决定，不能扫描或原位改写该目录的同名文件。
    if pkg.parent.name not in ("site-packages", "dist-packages"):
        if (pkg / "config.json").is_file() and not (pkg.parent / "config.json").is_file():
            return pkg
        return pkg.parent
    return Path.home() / ".assist"


def _protect(plain: bytes, purpose: bytes) -> bytes:
    import win32crypt

    return win32crypt.CryptProtectData(plain, "Assist", purpose, None, None, _UI_FORBIDDEN)


def _unprotect(cipher: bytes, purpose: bytes) -> bytes:
    import win32crypt

    return win32crypt.CryptUnprotectData(cipher, purpose, None, None, _UI_FORBIDDEN)[1]


def _purpose(path: Path) -> bytes:
    return ("assist/" + path.name.lower()).encode()


def _atomic_write(path: Path, payload: bytes) -> None:
    """临时文件与目标同目录，整个写入过程中均不生成明文副本。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".assist-", suffix=".tmp", delete=False
        ) as stream:
            temp = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def write_private(path: str | Path, value: dict, *, verify: bool = False) -> None:
    """先加密再落盘。其他系统只允许写原有的非凭据缓存。"""
    path = Path(path)
    plain = json.dumps(value, ensure_ascii=False).encode()
    if WINDOWS:
        try:
            cipher = _protect(plain, _purpose(path))
            if verify and _unprotect(cipher, _purpose(path)) != plain:
                raise ValueError
        except Exception:  # noqa: BLE001 - 包含 pywin32 平台异常，不向外传递私有数据
            raise StorageError(
                f"{path.name} 加密失败，请检查 Windows 用户和 pywin32 安装。未写入。"
            ) from None
        payload = json.dumps(
            {"protected": True, "format": _FORMAT, "data": base64.b64encode(cipher).decode("ascii")}
        ).encode()
    elif path.name in {"config.json", "session_cookies.json", "shu_session.json"} or value.get("smtp_pass"):
        raise StorageError("当前平台不支持 Windows DPAPI，请使用环境变量，登录态仅在内存中保留。")
    else:
        payload = plain
    _atomic_write(path, payload)


def read_private(path: str | Path, *, migrate: bool = True) -> dict:
    """读取私有 JSON，默认原位迁移旧格式，并拒绝损坏或跨用户密文。"""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise TypeError
        if "protected" in data or "format" in data:
            if not WINDOWS or data.get("protected") is not True or data.get("format") != _FORMAT:
                raise ValueError
            plain = _unprotect(base64.b64decode(data["data"], validate=True), _purpose(path))
            decoded = json.loads(plain)
            if not isinstance(decoded, dict):
                raise TypeError
            return decoded
    except Exception:  # noqa: BLE001 - 损坏的密文和平台解密错误都禁止回退到明文
        raise StorageError(
            f"无法读取 {path.name}，请检查文件是否完好并使用原 Windows 用户。原文件已保留。"
        ) from None
    if path.name == "shu_session.json":
        raise StorageError("教务会话必须使用 Windows DPAPI 密文。请清除会话后重新登录。")
    # 只迁移能识别的旧账号配置，避免误写工作目录里同名的其他程序配置。
    if path.name == "config.json" and not {"phone", "password"} <= data.keys():
        raise StorageError("config.json 缺少账号字段，请检查 XXT_HOME。原文件已保留。")
    if WINDOWS and migrate:
        write_private(path, data, verify=True)
    return data
