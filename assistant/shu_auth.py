"""上大教务直连与统一认证。所有操作由单一调用者串行执行。"""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from http.cookiejar import Cookie, DefaultCookiePolicy
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import requests
from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA

from assistant.shu import MAX_BYTES, ScheduleError
from xuexitong_mcp.storage import read_private, write_private

SSO = "newsso.shu.edu.cn"
JWXT = "jwxt.shu.edu.cn"
SSO_URL = "https://" + SSO
JWXT_URL = "https://" + JWXT
JWXT_CALLBACK = JWXT_URL + "/sso/shulogin"

_API_URLS = {
    "userLogin": SSO_URL + "/oauth/userLogin",
    "twoStep/send": SSO_URL + "/oauth/twoStep/send",
    "twoStep/verify": SSO_URL + "/oauth/twoStep/verify",
}
_SSO_ERRORS = {
    "badPassword": "账号或密码不对，请核对后再试。",
    "userNotFound": "账号或密码不对，请核对后再试。",
    "invalidCode": "验证码不对或已过期，请核对后再试。",
    "ipLimitExceeded": "请求太频繁，请稍后再试。",
    "userLocked": "账号已被锁定，请到学校统一认证网页查看。",
    "userNotAllowed": "这个账号暂时不能登录，请到学校统一认证网页查看。",
    "wecomAuthFailed": "企业微信验证没通过，请核对账号后再试。",
    "internalServerError": "学校统一认证暂时有点问题，请稍后再试。",
}
_REDIRECTS = (301, 302, 303, 307, 308)
_HOSTS = {JWXT, SSO}

# 统一认证公开登录页的 RSA 公钥。服务端更换密钥时按登录页更新。
SSO_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDl/aCgRl9f/4ON9MewoVnV58OL
OU2ALBi2FKc5yIsfSpivKxe7A6FitJjHva3WpM7gvVOinMehp6if2UNIkbaN+plW
f5IwqEVxsNZpeixc4GsbY9dXEk3WtRjwGSyDLySzEESH/kpJVoxO7ijRYqU+2oSR
wTBNePOk1H+LRQokgQIDAQAB
-----END PUBLIC KEY-----"""


def _split(url: str):
    try:
        if not isinstance(url, str) or re.search(r"[\x00-\x20\x7f\\]", url):
            raise ValueError
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.port not in (None, 443)):
            raise ValueError
        return parts
    except ValueError:
        raise ScheduleError("学校返回了无法使用的跳转地址。") from None


def _school_url(url: str) -> str:
    parts = _split(url)
    if parts.hostname not in _HOSTS:
        raise ScheduleError("学校返回了未受支持的登录地址。")
    return urlunsplit(parts._replace(fragment=""))


def _location(base: str, value: str, *, upgrade_jwxt=False) -> str:
    """只升级教务服务器重定向里同主机的 HTTP 地址。"""
    try:
        if not isinstance(value, str) or not value or re.search(r"[\x00-\x20\x7f\\]", value):
            raise ValueError
        target = urljoin(base, value)
        parts = urlsplit(target)
        if (upgrade_jwxt and urlsplit(base).hostname == JWXT and parts.scheme == "http"
                and parts.netloc.lower() == JWXT):
            target = urlunsplit(parts._replace(scheme="https"))
    except ValueError:
        raise ScheduleError("学校返回了无法使用的跳转地址。") from None
    return _school_url(target)


class LoginRequired(ScheduleError):
    """现有会话不足以继续。"""


@dataclass(frozen=True)
class _Reply:
    status: int
    url: str = field(repr=False)
    body: bytes = field(repr=False)
    location: str = field(default="", repr=False)

    def json(self) -> dict:
        try:
            data = json.loads(self.body)
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, RecursionError):
            raise ScheduleError("学校返回的数据格式变了，请稍后再试。") from None


class _SchoolSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False
        self.cookies.set_policy(DefaultCookiePolicy(strict_ns_domain=DefaultCookiePolicy.DomainStrictNonDomain))
        self.headers.update({"User-Agent": "Mozilla/5.0 Assist/2.0"})

    def prepare_request(self, request):
        # requests 的合并 CookieJar 会丢掉 host-only 策略。用原 jar 重新生成头。
        prepared = super().prepare_request(request)
        prepared.headers.pop("Cookie", None)
        prepared.prepare_cookies(self.cookies)
        return prepared


def _cookie_domain(domain: str) -> bool:
    return domain.lower().lstrip(".") in _HOSTS


@dataclass(frozen=True)
class Challenge:
    """仅向界面暴露学校本次允许的验证方式。"""

    methods: tuple[str, ...]


class ShuSession:
    """复用应用会话，按需走学校 OAuth2 和手动两步验证。"""

    def __init__(self, path: Path, *, http=None):
        self.path = path
        self.http = http if http is not None else _SchoolSession()
        self.device_id = secrets.token_hex(16)
        self.remember = False
        self.save_error = ""
        self.checked_file = False
        self._challenge = None
        self._remember_after_login: bool | None = None
        self._encrypted = None
        self._sent = None
        self._last_send = float("-inf")
        self._last_auth = float("-inf")

    def load(self):
        """读取用户确认保存的学校站点 Cookie 和设备 ID。"""
        if self.checked_file:
            return
        jar = requests.cookies.RequestsCookieJar()
        try:
            data = read_private(self.path)
            if data:
                device = data["deviceId"]
                rows = data["cookies"]
                if (data["version"] != 1 or not re.fullmatch(r"[a-f0-9]{32}", device)
                        or not isinstance(rows, list) or len(rows) > 150):
                    raise ValueError
                for row in rows:
                    cookie = Cookie(**row)
                    if _cookie_domain(cookie.domain) and not cookie.is_expired():
                        jar.set_cookie(cookie)
                self.http.cookies.update(jar)
                self.device_id, self.remember = device, True
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError):
            raise ScheduleError("无法读取教务会话，请清除会话后重新登录。") from None
        self.checked_file = True

    def save(self, *, defer_error=False):
        """仅在用户授权后保存会话，授权后的写入错误可交给同步流程报告。"""
        self.save_error = ""
        if not self.remember:
            return
        self.http.cookies.clear_expired_cookies()
        rows = [vars(cookie) for cookie in self.http.cookies if _cookie_domain(cookie.domain)]
        # Cookie.__init__ 使用 rest，实例属性名是 _rest。
        cookies = [{**{k: v for k, v in row.items() if k != "_rest"},
                    "rest": row.get("_rest", {})} for row in rows]
        try:
            write_private(self.path, {"version": 1, "deviceId": self.device_id,
                                      "cookies": cookies})
        except (OSError, RuntimeError, ValueError):
            self.save_error = "无法加密保存教务会话，请检查 Windows 用户和数据目录。"
            if not defer_error:
                raise ScheduleError(self.save_error) from None

    def set_retention(self, remember: bool):
        """应用本次登录的保留选项。"""
        if not remember and self.remember:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                self.remember = False
                raise ScheduleError("无法删除先前保存的会话，请在设置里清除。") from None
        self.remember = remember

    def clear(self):
        """清除磁盘与内存中的教务会话。"""
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            raise ScheduleError("无法清除教务会话，请检查数据目录权限。") from None
        self.http.cookies.clear()
        self.checked_file = True
        self.remember = False
        self.save_error = ""
        self.cancel_challenge()

    def reset_authorization(self):
        """取消本次授权，不影响之前保存的会话。"""
        self.cancel_challenge()

    def cancel_challenge(self):
        """释放登录表单和两步验证上下文。"""
        self._challenge = self._encrypted = self._sent = None
        self._remember_after_login = None

    def request(self, method: str, url: str, *, _api_response=False, **kwargs) -> _Reply:
        """单次有界 HTTPS 请求，跳转交由各流程显式处理。"""
        url = _school_url(url)
        host = urlsplit(url).hostname
        if method not in ("GET", "POST"):
            raise ScheduleError("教务仅支持查询和登录。")
        if method == "POST" and ("Origin" not in kwargs.get("headers", {})):
            kwargs["headers"] = {**kwargs.get("headers", {}), "Origin": "https://" + host}
        try:
            with self.http.request(method, url, allow_redirects=False, stream=True, verify=True,
                                   timeout=(5, 12), **kwargs) as response:
                status = response.status_code
                if not _api_response:
                    if status == 429:
                        raise ScheduleError("学校请求有点多，请稍后再试。")
                    if status >= 500:
                        raise ScheduleError("学校服务暂时不可用，请稍后再试。")
                body = bytearray()
                started = time.monotonic()
                # 登录接口的非 200 响应也可能包含已知业务错误码。
                if status not in _REDIRECTS:
                    for chunk in response.iter_content(chunk_size=8192):
                        body.extend(chunk)
                        if len(body) > MAX_BYTES or time.monotonic() - started > 20:
                            if _api_response and status != 200:
                                body.clear()
                                break
                            raise ScheduleError("学校回复太大或太慢，请稍后再试。")
                return _Reply(status, response.url, bytes(body), response.headers.get("Location", ""))
        except requests.exceptions.SSLError:
            raise ScheduleError("学校站点的证书校验失败，请检查系统时间或稍后再试。") from None
        except (requests.RequestException, OSError, UnicodeError, ValueError):
            raise ScheduleError("连不上学校。校外请先连接学校 aTrust，再试一次。") from None

    def _api(self, step, data):
        """调用固定的统一认证接口，只返回允许展示的错误。"""
        headers = {"Accept": "application/json", "Referer": SSO_URL + "/"}
        response = self.request("POST", _API_URLS[step], _api_response=True, headers=headers, json=data)
        status = response.status
        if type(status) is not int or not 100 <= status <= 599:
            raise ScheduleError("学校登录接口返回了无效的 HTTP 状态。")
        try:
            result = response.json()
        except ScheduleError:
            if status == 200:
                raise
            result = {}
        code = result.get("message")
        if isinstance(code, str) and code in _SSO_ERRORS:
            raise ScheduleError(_SSO_ERRORS[code])
        if status == 200:
            return result
        details = f"（步骤：{step}，HTTP {status}）"
        if status in (401, 403):
            raise LoginRequired("学校需要重新验证身份" + details)
        if status == 429:
            raise ScheduleError("请求太频繁，请稍后再试" + details)
        raise ScheduleError("学校登录接口暂时不可用" + details)

    def _authorize(self, url):
        """沿已知学校站点的登录跳转建立教务会话。"""
        prefix = "/oauth2/login/"
        for _ in range(8):
            url = _school_url(url)
            parts = urlsplit(url)
            if parts.hostname == SSO and not (parts.path in ("/oauth/authorize", "/oauth2/authorize")
                                                or parts.path.startswith(prefix)):
                raise ScheduleError("学校统一认证页面暂不支持，请稍后再试。")
            response = self.request("GET", url)
            if response.status in _REDIRECTS:
                url = _location(url, response.location, upgrade_jwxt=True)
                continue
            if response.status == 200:
                if parts.hostname == JWXT:
                    return
                token = parts.path.removeprefix(prefix) if parts.path.startswith(prefix) else ""
                if re.fullmatch(r"[A-Za-z0-9_%+/=-]{1,8192}", token):
                    self._challenge = unquote(token)
                    raise LoginRequired("请登录上大统一身份认证。")
                raise ScheduleError("学校统一认证页面暂不支持，请稍后再试。")
            raise LoginRequired("学校需要重新验证身份。")
        raise ScheduleError("学校登录跳转次数过多，请稍后再试。")

    def renew(self, reason):
        """用统一认证会话尝试静默续期一次。"""
        if self._challenge:
            raise LoginRequired("请先完成上大统一身份认证。")
        self._authorize(getattr(reason, "url", "") or JWXT_CALLBACK)
        self.save(defer_error=True)

    @property
    def can_login(self):
        return bool(self._challenge)

    def login(self, username: str, password: str, *, remember: bool | None = None) -> Challenge | None:
        """提交用户本次输入的账号密码，返回学校要求的两步验证选项。"""
        if not self._challenge:
            raise LoginRequired("请先点同步，打开学校登录流程。")
        if time.monotonic() - self._last_auth < 3:
            raise ScheduleError("登录请求刚发出，请稍等再试。")
        try:
            if not username.strip() or len(username) > 128 or not password:
                raise ValueError
            ciphertext = PKCS1_v1_5.new(RSA.import_key(SSO_PUBLIC_KEY)).encrypt(password.encode())
            params = self._challenge
            normalized = params.replace(" ", "+")
            decoded = json.loads(base64.urlsafe_b64decode(normalized + "=" * (-len(normalized) % 4)))
            if not isinstance(decoded, dict) or decoded.get("redirectUri") != JWXT_CALLBACK:
                raise ValueError
        except (ValueError, UnicodeError, RecursionError):
            raise ScheduleError("请检查账号密码或重新发起学校登录。") from None
        # 学校登录表单里的 tenantId 由租户选择器给出，上大单租户入口无需另选。
        payload = {"username": username.strip(), "password": base64.b64encode(ciphertext).decode(),
                   "params": params}
        if isinstance(decoded.get("tenantId"), (str, int)):
            payload["tenantId"] = decoded["tenantId"]
        self._encrypted = self._sent = None
        self._last_auth = time.monotonic()
        result = self._api("userLogin", payload)
        if result.get("message") != "success":
            raise ScheduleError("学校没有通过登录，请核对账号密码或稍后再试。")
        if result.get("twoStepRequired"):
            methods = result.get("twoStepMethods")
            methods = tuple(k for k in ("wecom", "sms") if isinstance(methods, dict) and k in methods)
            if not methods:
                raise ScheduleError("请先在统一身份认证网页完成两步验证设置。")
            self._encrypted = (payload, methods)
            self._remember_after_login = remember
            return Challenge(methods)
        self._complete(result, remember)
        return None

    def send_code(self, method):
        """按用户选择发送一次学校验证码，任何结果都进入冷却。"""
        if not self._encrypted or method not in self._encrypted[1]:
            raise ScheduleError("请先选择学校提供的验证方式。")
        if time.monotonic() - self._last_send < 60:
            raise ScheduleError("刚刚请求过验证码，请等 60 秒再试。")
        self._last_send = time.monotonic()
        result = self._api("twoStep/send", {"method": method})
        confirmed = (result.get("success") is True or result.get("code") == 0
                     or result.get("message") in ("success", "ok"))
        if not confirmed or result.get("success") is False:
            raise ScheduleError("验证码没有发成功，请稍后重试。")
        self._sent = method

    def verify_code(self, code):
        """按学校流程提交本次登录的验证码。"""
        if not self._encrypted or not self._sent or not re.fullmatch(r"[0-9]{4,8}", code.strip()):
            raise ScheduleError("请先发送验证码，再填写收到的数字。")
        if time.monotonic() - self._last_auth < 3:
            raise ScheduleError("请稍等几秒再提交验证码。")
        self._last_auth = time.monotonic()
        result = self._api("twoStep/verify",
                           {**self._encrypted[0], "method": self._sent, "code": code.strip()})
        if result.get("message") != "success":
            raise ScheduleError("学校没有通过验证，请核对验证码。")
        self._complete(result, self._remember_after_login)

    def _complete(self, result, remember):
        self.cancel_challenge()
        if remember is not None:
            self.set_retention(remember)
        # 回调可能失败，先保存统一认证刚签发的会话。
        self.save(defer_error=True)
        url = _location(SSO_URL, result.get("redirectUri"))
        if urlsplit(url)._replace(query="", fragment="").geturl() != JWXT_CALLBACK:
            raise ScheduleError("学校登录回调地址不受支持。")
        self._authorize(url)
        self.save(defer_error=True)
