"""桌面端学习通账号管理，由巡检线程独占会话和凭据。"""

import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

from xuexitong_mcp.client import AuthResult, ChaoxingClient, URL_BASE
from xuexitong_mcp.storage import _atomic_write, read_private, write_private

LOGIN_GUIDE = "请到「详情 → 设置 → 学习通账号」登录。"


def mask_phone(phone: str) -> str:
    """只保留有效手机号的前三位和后四位。"""
    return f"{phone[:3]}****{phone[-4:]}" if re.fullmatch(r"[0-9]{11}", phone) else ""


class DesktopClient(ChaoxingClient):
    """复用协议层，把凭据来源和会话落盘时机交给桌面端。"""

    def __init__(self, root: Path, *, credentials=(None, None)):
        super().__init__(config_dir=root, load_saved_session=False)
        self.credentials = credentials
        self.persist = False
        self.authenticated = False
        self.checked = False

    def _load_credentials(self):
        return self.credentials

    def _save_cookies(self):
        if self.persist:
            super()._save_cookies()

    def login(self, phone=None, password=None):
        try:
            result = super().login(phone, password)
        except requests.RequestException:
            return AuthResult(False, "连不上学习通，请检查网络后再试。")
        except Exception:
            return AuthResult(False, "这次没能登录学习通，请稍后再试。")
        if not result.ok:
            return AuthResult(False, "登录没成功，请检查手机号和密码，或到学习通确认是否需要验证。")
        return AuthResult(True, "已登录")

    def ensure_login(self, force=False):
        self.checked = True
        if not self.session.cookies and not all(self.credentials):
            self.authenticated = False
            return AuthResult(False, LOGIN_GUIDE)
        self.authenticated = super().ensure_login(force).ok
        if not self.authenticated:
            self._login_checked_at = 0.0
        return AuthResult(self.authenticated, "已登录" if self.authenticated else LOGIN_GUIDE)

    def retire(self):
        """丢弃旧账号的内存凭据与连接。"""
        self.authenticated = False
        self.credentials = (None, None)
        self.session.cookies.clear()
        self.session.close()


class LearningAccount:
    """准备新会话，校验后才替换旧会话与磁盘凭据。"""

    def __init__(self, root: Path, store):
        self.root = root
        self.store = store
        self.client = None
        self.masked = ""
        self.uses_env = False
        self.message = ""
        self.has_local = False
        self.pending_check = False

    @staticmethod
    def env_credentials():
        return os.environ.get("CHAOXING_PHONE"), os.environ.get("CHAOXING_PASSWORD")

    def restore(self):
        """读取已有会话，等正常巡检确认登录状态。"""
        if self.client is not None:
            self.client.retire()
        self.uses_env = False
        self.message = ""
        account = self.store.learning_account()
        mode = account.get("mode")
        credentials = (None, None)
        cookies = {}
        if mode != "off":
            try:
                env = self.env_credentials()
                if mode is None and all(env):
                    self.uses_env = True
                    credentials = env
                elif mode != "session":
                    cfg = read_private(self.root / "config.json", migrate=False)
                    credentials = (str(cfg.get("phone") or "").strip(), cfg.get("password"))
            except Exception:
                self.message = "读不了已保存的账号，请重新登录。"
            try:
                cookies = read_private(self.root / "session_cookies.json", migrate=False)
            except Exception:
                self.message = "读不了已保存的会话，请重新登录。"
        self.client = DesktopClient(self.root, credentials=credentials)
        self.has_local = any((self.root / name).exists() for name in
                             ("config.json", "session_cookies.json"))
        for name, value in cookies.items():
            if isinstance(value, str):
                self.client.session.cookies.set(name, value, domain=".chaoxing.com", secure=True)
        self.client.persist = True
        saved_mask = account.get("phone")
        if not isinstance(saved_mask, str) or not re.fullmatch(r"[0-9]{3}\*{4}[0-9]{4}", saved_mask):
            saved_mask = ""
        self.masked = mask_phone(credentials[0] or "") or saved_mask
        self.pending_check = self.can_sync()

    def can_sync(self) -> bool:
        return bool(self.client and (self.client.session.cookies or all(self.client.credentials)))

    def state(self):
        """只将状态、固定文案和脱敏号码送到 UI。"""
        logged_in = bool(self.client and self.client.authenticated)
        return {"loggedIn": logged_in, "checking": self.pending_check,
                "phone": self.masked if logged_in else "", "usesEnv": self.uses_env,
                "envAvailable": all(self.env_credentials()), "hasLocal": self.has_local,
                "message": self.message}

    def note_sync(self):
        if self.client.checked:
            self.message = "" if self.client.authenticated else LOGIN_GUIDE
            self.pending_check = False

    def sign_in(self, phone: str, password: str, remember: bool) -> tuple[bool, str]:
        """在独立会话里登录并探测主页，成功后才替换账号。"""
        phone = phone.strip()
        masked = mask_phone(phone)
        if not masked or not password:
            return False, "请填 11 位手机号和学习通密码。"
        candidate = None
        try:
            candidate = DesktopClient(self.root)
            result = candidate.login(phone, password)
            if not result.ok:
                return False, result.msg
            page = candidate.session.get(URL_BASE, timeout=candidate.timeout)
            if (not 200 <= page.status_code < 300 or candidate._is_login_redirect(page)
                    or not candidate.session.cookies):
                return False, "没能确认学习通登录，请稍后再试。"
            candidate._base_html = page.text
            cookies = candidate.session.cookies
            old = self.client.session.cookies
            # 同账号重登可保留缓存。身份未知时清掉旧学习通数据，避免串号。
            new_ids = {c.value for c in cookies if c.name == "_uid" and c.value}
            old_ids = {c.value for c in old if c.name == "_uid" and c.value}
            same_account = len(new_ids) == 1 and new_ids == old_ids
            config = {"phone": phone, "password": password} if remember else None
            self._persist(config, {c.name: c.value for c in cookies},
                          mode="saved" if remember else "session", masked=masked,
                          reset=not same_account)
            candidate.credentials = (phone, password) if remember else (None, None)
            candidate.authenticated = candidate.checked = True
            candidate.persist = True
            self.client.retire()
            self.client = candidate
            self.masked = masked
            self.has_local = True
            self.uses_env = self.pending_check = False
            self.message = "已登录，正在同步课表和待办。"
            return True, self.message
        except requests.RequestException:
            return False, "连不上学习通，请检查网络后再试。"
        except Exception:
            return False, "没能保存登录状态，请检查数据目录权限后再试。"
        finally:
            if candidate is not None and self.client is not candidate:
                candidate.retire()

    def sign_out(self) -> tuple[bool, str]:
        """删除本地凭据和会话，记住桌面端已退出。"""
        try:
            self._persist(None, None, mode="off", masked="", reset=True)
        except Exception:
            return False, "没能清除登录状态，请检查数据目录权限后再试。"
        self.client.retire()
        self.masked = ""
        self.has_local = False
        self.uses_env = self.pending_check = False
        self.message = "已退出学习通。"
        return True, self.message

    def _persist(self, config, cookies, *, mode, masked, reset):
        """先准备 DPAPI 密文，再替换文件。中途失败时恢复原文件。"""
        files = {"config.json": config, "session_cookies.json": cookies}
        self.root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".assist-account-", dir=self.root) as staging:
            originals = {}
            for name, data in files.items():
                path = self.root / name
                try:
                    originals[name] = path.read_bytes()
                except FileNotFoundError:
                    originals[name] = None
                if data is not None:
                    write_private(Path(staging) / name, data, verify=True)
            changed = []
            try:
                for name, data in files.items():
                    path = self.root / name
                    if data is None:
                        path.unlink(missing_ok=True)
                    else:
                        os.replace(Path(staging) / name, path)
                    changed.append(name)
                self.store.set_learning_account(mode, masked, reset=reset)
            except Exception:
                for name in reversed(changed):
                    path = self.root / name
                    if originals[name] is None:
                        path.unlink(missing_ok=True)
                    else:
                        _atomic_write(path, originals[name])
                raise
