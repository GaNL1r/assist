"""上大协议测试。所有账户、Cookie 和网络响应都是离线样例。"""

import base64
import json
from datetime import datetime
from unittest.mock import patch

import pytest
import requests

from assistant.shu import ScheduleError
from assistant.shu_auth import JWXT_CALLBACK, JWXT_URL, SSO_URL, LoginRequired, ShuSession, _Reply
from assistant.shu_client import EXAMS, EXAMS_PAGE, SCHEDULE, SCHEDULE_PAGE, ShuClient, _form, parse_exams
from assistant.snapshot import exam_summary, exams_view, task_view
from assistant.store import Store
from xuexitong_mcp.storage import write_private

TERM = ("2026", "12")
SCHEDULE_DATA = {"kbList": [{"kcmc": "图论", "xqj": 2, "jcs": "1-2", "zcd": "1-10周(单)", "xh": "private"}]}
AUTHORIZE = SSO_URL + "/oauth/authorize?client_id=fixture"
TERM_FORM = b'<select id="xnm"><option value="2026" selected></select>'
EXAM_DATA = {"kcmc": "图论", "ksmc": "期末考试", "kssj": "2026-12-18(09:00-11:00)",
             "cdmc": "A101", "cdxqmc": "宝山", "zwh": 7, "xh": "private"}


def response(url, body=None, *, status=200, target=""):
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    return _Reply(status, url, body, target)


def book(session, handler):
    return patch.object(session, "request", side_effect=handler)


def test_direct_allowlist_and_no_local_service(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")
    with patch.object(auth.http, "request") as network:
        for url in ("http://jwxt.shu.edu.cn/", "https://jwxt.shu.edu.cn.invalid/", "https://jwxt.shu.edu.cn:444/",
                    "https://jwxt.shu.edu.cn@127.0.0.1/", "https://127.0.0.1:5000/api/schedule",
                    "https://webvpn.shu.edu.cn/", "https://https-jwxt-shu-edu-cn-443.webvpn.shu.edu.cn/"):
            with pytest.raises(ScheduleError):
                auth.request("GET", url)
        network.assert_not_called()
    assert not hasattr(__import__("assistant.shu", fromlist=["read_local_schedule"]), "read_local_schedule")


def test_strict_http_transport_and_redaction(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")
    for exception, message in ((requests.exceptions.SSLError, "证书"), (requests.Timeout, "连不上")):
        with patch.object(auth.http, "request", side_effect=exception("secret xh cookie")) as request:
            with pytest.raises(ScheduleError, match=message) as caught:
                auth.request("GET", JWXT_URL)
            assert "secret" not in str(caught.value)
            assert caught.value.__suppress_context__
            assert request.call_args.kwargs["allow_redirects"] is False
            assert request.call_args.kwargs["verify"] is True
    with book(auth, lambda *_args, **_kwargs: response(JWXT_URL, status=302, target="https://evil.invalid/private")) as req:
        with pytest.raises(ScheduleError, match="未受支持"):
            ShuClient(auth).sync(exams_only=True)
        assert req.call_count == 1


@pytest.mark.parametrize("status", [200, 400])
@pytest.mark.parametrize(("step", "code", "message"), [
    ("userLogin", "badPassword", "账号或密码不对"),
    ("userLogin", "userNotFound", "账号或密码不对"),
    ("twoStep/verify", "invalidCode", "验证码不对或已过期"),
    ("twoStep/send", "ipLimitExceeded", "请求太频繁"),
    ("userLogin", "userLocked", "账号已被锁定"),
    ("userLogin", "userNotAllowed", "这个账号暂时不能登录"),
    ("twoStep/verify", "wecomAuthFailed", "企业微信验证没通过"),
    ("userLogin", "internalServerError", "学校统一认证暂时有点问题"),
])
def test_sso_api_allowlists_errors(tmp_path, status, step, code, message):
    auth = ShuSession(tmp_path / "shu_session.json")
    body = {"message": code, "extra": "private-response"}
    with book(auth, lambda _, url, **_kw: response(url, body, status=status)) as request:
        with pytest.raises(ScheduleError, match=message) as caught:
            auth._api(step, {"fixture": "private-request"})
    assert "private" not in str(caught.value) and code not in str(caught.value)
    assert request.call_args.args == ("POST", f"{SSO_URL}/oauth/{step}")
    assert request.call_args.kwargs["headers"] == {"Accept": "application/json", "Referer": SSO_URL + "/"}


@pytest.mark.parametrize(("step", "path", "status", "body", "error"), [
    ("userLogin", "/oauth/userLogin", 401, b"private-html", LoginRequired),
    ("userLogin", "/oauth/userLogin", 400, b'{"message":"private-user"}', ScheduleError),
    ("twoStep/send", "/oauth/twoStep/send", 429, b"private-html", ScheduleError),
    ("twoStep/verify", "/oauth/twoStep/verify", 500, b'{"message":["private-code"]}', ScheduleError),
])
def test_api_diagnostics_only_contain_fixed_step_and_status(tmp_path, step, path, status, body, error):
    auth = ShuSession(tmp_path / "shu_session.json")
    origin = SSO_URL
    reply = requests.Response()
    reply.status_code = status
    reply.url = origin + path + ("&" if "?" in path else "?") + "token=private-token"
    reply.headers["Location"] = origin + "/?state=private-state"
    reply.headers["Set-Cookie"] = "session=private-cookie"
    reply._content = body
    reply._content_consumed = True
    with patch.object(auth.http, "request", return_value=reply) as request:
        with pytest.raises(error) as caught:
            auth._api(step, {})
    assert str(caught.value).endswith(f"（步骤：{step}，HTTP {status}）")
    assert "private" not in str(caught.value) and "badPassword" not in str(caught.value)
    assert "账号或密码" not in str(caught.value)
    assert request.call_args.args == ("POST", origin + path)
    assert request.call_args.kwargs["headers"] == {"Accept": "application/json", "Referer": origin + "/",
                                                   "Origin": origin}
    assert request.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("target", ["http://newsso.shu.edu.cn/oauth/authorize",
                                    "http://jwxt.shu.edu.cn:81/sso/shulogin",
                                    "http://jwxt.shu.edu.cn@external.invalid/sso/shulogin",
                                    "https://external.invalid/private", "//external.invalid/private"])
def test_redirect_cannot_leave_https_school_hosts(tmp_path, target):
    auth = ShuSession(tmp_path / "shu_session.json")
    with book(auth, lambda *args, **kw: response(EXAMS_PAGE, status=302, target=target)) as req:
        with pytest.raises(ScheduleError, match="跳转地址|登录地址"):
            ShuClient(auth).sync(exams_only=True)
    req.assert_called_once()


def test_sso_cannot_request_plain_http_jwxt_callback(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")
    with book(auth, lambda *args, **kw: response(AUTHORIZE, status=302,
                                                 target=JWXT_CALLBACK.replace("https:", "http:"))) as req:
        with pytest.raises(ScheduleError, match="跳转地址"):
            auth._authorize(AUTHORIZE)
    req.assert_called_once_with("GET", AUTHORIZE)


def test_dpapi_roundtrip_no_cleartext_host_only_and_no_plain_fallback(tmp_path):
    path = tmp_path / "shu_session.json"
    auth = ShuSession(path)
    fixed = auth.device_id
    auth.remember = True
    for name, domain in (("SHU_OAUTH2", "newsso.shu.edu.cn"), ("JSESSIONID", "jwxt.shu.edu.cn"),
                         ("VPN", "webvpn.shu.edu.cn"), ("JSESSIONID", JWXT_URL[8:]),
                         ("ambient", ".shu.edu.cn"), ("foreign", "test.invalid")):
        cookie = requests.cookies.create_cookie(name, "private-secret", domain=domain, secure=True)
        cookie.domain_specified = False
        auth.http.cookies.set_cookie(cookie)
    with patch("xuexitong_mcp.storage.WINDOWS", True), \
            patch("xuexitong_mcp.storage._protect", side_effect=lambda data, _purpose: data[::-1]) as protect, \
            patch("xuexitong_mcp.storage._unprotect", side_effect=lambda data, _purpose: data[::-1]):
        rows = [{**{key: value for key, value in vars(cookie).items() if key != "_rest"},
                 "rest": cookie._rest} for cookie in auth.http.cookies]
        write_private(path, {"version": 1, "deviceId": fixed, "cookies": rows})  # 模拟旧版容器。
        assert protect.call_args.args[1] == b"assist/shu_session.json"
        assert b"private-secret" not in path.read_bytes()
        restored = ShuSession(path)
        restored.load()
        assert restored.device_id == fixed and restored.remember
        assert set(restored.http.cookies.get_dict()) == {"SHU_OAUTH2", "JSESSIONID"}
        for url, name in ((SSO_URL, "SHU_OAUTH2"), (JWXT_URL, "JSESSIONID")):
            prepared = restored.http.prepare_request(requests.Request("GET", url))
            assert prepared.headers["Cookie"] == name + "=private-secret"
        restored.save()
        assert json.loads(path.read_bytes())["protected"] is True
        restored.clear()
        assert not path.exists() and not list(restored.http.cookies)
        path.write_text('{}')
        with pytest.raises(ScheduleError, match="清除"):
            ShuSession(path).load()
    with patch("xuexitong_mcp.storage.WINDOWS", False):
        with pytest.raises(ScheduleError, match="加密"):
            auth.save()
    assert path.read_text() == '{}'


def test_service_cookies_preferred_defaults_and_exam_pagination(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")
    calls = []

    def query(method, url, **kw):
        calls.append((method, url))
        if url == SCHEDULE_PAGE:
            return response(url, b'<select name="xnm"><option value="2025"><option selected value="2026">'
                                 b'</select><input id="xqm" value="12">')
        if url == EXAMS_PAGE:
            return response(url, TERM_FORM + b'<select name="xqm"><option value="3" selected></select>')
        if url == SCHEDULE:
            assert (kw["data"]["xnm"], kw["data"]["xqm"]) == TERM
            assert kw["data"]["kzlx"] == "ck"
            return response(url, SCHEDULE_DATA)
        assert url.startswith(EXAMS + "?doType=query")
        assert (kw["data"]["xnm"], kw["data"]["xqm"]) == ("2026", "3")
        assert kw["data"]["queryModel.showCount"] == "100"
        page = int(kw["data"]["queryModel.currentPage"])
        item = EXAM_DATA if page == 1 else dict(EXAM_DATA, kcmc="线代")
        return response(url, {"items": [item], "totalCount": 2, "totalPage": 2, "currentPage": page})

    with book(auth, query):
        result = ShuClient(auth).sync()
    assert calls[0] == ("GET", SCHEDULE_PAGE) and len(calls) == 5
    assert result.term == TERM and result.exam_term == ("2026", "3")
    assert result.lessons[0]["weeks"] == "1,3,5,7,9"
    assert len(result.exams) == 2 and "private" not in str(result)


@pytest.mark.parametrize("html, expected", [
    ('<select name="xnm"><option value="2025"><option value="2026" selected>'
     '</select><select id="xqm"><option value="3" selected="selected"><option value="12"></select>', ("2026", "3")),
    ('<input type="hidden" id="xnm_hide" name="year1" value="2026">'
     '<input type="hidden" name="xqm_hide" value="16">', ("2026", "16")),
    ('''<script>var xnm = '2026'; $("#xqm_hide").val("12");</script>''', TERM),
    ('''<input id="cx_xnm" value="2026"><script>document.getElementById('xqm').value=16;</script>''',
     ("2026", "16")),
    ('<input name="xnm" value="2026"><select name="xqm"><option value="12">'
     '<option value="" selected></select>', ("2026", "")),
    ('<input name="xnm" value="2026"><select name="xqm"><option value="">'
     '<option value="12"></select>', ("2026", "")),
])
def test_term_form_extracts_defaults_without_picking_an_arbitrary_option(html, expected):
    assert _form(html.encode()).defaults == dict(zip(("xnm", "xqm"), expected))


@pytest.mark.parametrize("legacy", [False, True])
def test_exams_only_falls_back_to_timetable_default_when_all_terms_selected(tmp_path, legacy):
    auth = ShuSession(tmp_path / "shu_session.json")
    primary = JWXT_URL + "/jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151&layout=default"
    old = primary.replace("cxXskbcxIndex", "cxXskbIndex")
    exam_page = EXAMS + "?gnmkdm=N358105&layout=default"
    exam_query = EXAMS + "?doType=query&gnmkdm=N358105"
    calls = []

    def query(method, url, **kwargs):
        calls.append((method, url))
        if url == exam_page:
            return response(url, b'<input id="xnm" value="2025"><select name="xqm">'
                                 b'<option selected value=""><option value="3"></select>')
        if url == primary and legacy:
            return response(url, status=404)
        if url in (primary, old):
            return response(url, b'<input id="xnm_hide" value="2026"><input name="xqm_hide" value="12">')
        assert url == exam_query
        assert (kwargs["data"]["xnm"], kwargs["data"]["xqm"]) == TERM
        return response(url, {"items": []})

    with book(auth, query):
        result = ShuClient(auth).sync(exams_only=True)
    assert calls == [("GET", exam_page), ("GET", primary),
                     *([("GET", old)] if legacy else []), ("POST", exam_query)]
    assert result.term == TERM and result.exams == [] and result.lessons is None


@pytest.fixture
def fake_dpapi():
    def reverse_bytes(data, _purpose):
        return data[::-1]

    with patch("xuexitong_mcp.storage.WINDOWS", True), \
            patch("xuexitong_mcp.storage._protect", side_effect=reverse_bytes), \
            patch("xuexitong_mcp.storage._unprotect", side_effect=reverse_bytes):
        yield


@pytest.mark.parametrize("two_step, remember", [(False, True), (True, True), (True, False)])
@pytest.mark.parametrize("callback_fails", [False, True])
def test_interactive_sso_is_saved_before_jwxt_callback(tmp_path, fake_dpapi, two_step, remember, callback_fails):
    path = tmp_path / "shu_session.json"
    auth = ShuSession(path)
    auth.load()
    auth._challenge = base64.urlsafe_b64encode(json.dumps({"redirectUri": JWXT_CALLBACK}).encode()).decode()
    callback = JWXT_CALLBACK + "?code=fixture"

    def mock(method, url, **kw):
        if url == SSO_URL + "/oauth/userLogin" and two_step:
            return response(url, {"message": "success", "twoStepRequired": True,
                                  "twoStepMethods": {"wecom": "fixture", "sms": "fixture"}})
        if url == SSO_URL + "/oauth/twoStep/send":
            assert kw["json"] == {"method": "sms"}
            return response(url, {"message": "success"})
        if url in (SSO_URL + "/oauth/userLogin", SSO_URL + "/oauth/twoStep/verify"):
            assert kw["json"]["password"] != "fixture-password"
            if two_step:
                assert kw["json"]["code"] == "123456" and kw["json"]["method"] == "sms"
            auth.http.cookies.set("SHU_OAUTH2", "fixture", domain="newsso.shu.edu.cn", secure=True)
            return response(url, {"message": "success", "redirectUri": callback})
        assert method == "GET" and url == callback
        assert path.exists() is remember
        saved = ShuSession(path)
        saved.load()
        assert saved.http.cookies.get("SHU_OAUTH2") == ("fixture" if remember else None)
        assert saved.http.cookies.get("JSESSIONID") is None
        if callback_fails:
            return response(url, status=403)
        auth.http.cookies.set("JSESSIONID", "fixture-jwxt", domain="jwxt.shu.edu.cn", secure=True)
        return response(url, b"index")

    def login():
        challenge = auth.login("fixture-user", "fixture-password", remember=remember)
        if two_step:
            assert challenge.methods == ("wecom", "sms")
            auth.send_code("sms")
            with pytest.raises(ScheduleError, match="60 秒"):
                auth.send_code("sms")
            auth._last_auth = float("-inf")
            auth.verify_code("123456")

    with book(auth, mock):
        if callback_fails:
            with pytest.raises(LoginRequired):
                login()
        else:
            login()
    saved = ShuSession(path)
    saved.load()
    assert saved.http.cookies.get("SHU_OAUTH2") == ("fixture" if remember else None)
    assert saved.http.cookies.get("JSESSIONID") == ("fixture-jwxt" if remember and not callback_fails else None)


def test_session_write_failure_does_not_interrupt_authorized_queries(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")
    auth.remember = True
    with (book(auth, lambda _, url, **kw: response(url, {"items": []})),
          patch("assistant.shu_auth.write_private", side_effect=OSError("private path"))):
        result = ShuClient(auth).sync(*TERM, exams_only=True)
    assert result.exams == [] and result.warnings == (auth.save_error,)
    assert "无法加密" in auth.save_error and "private path" not in auth.save_error


def test_direct_silent_renew_followed_by_empty_or_nonempty_queries(tmp_path, fake_dpapi):
    path = tmp_path / "shu_session.json"
    saved = ShuSession(path)
    saved.remember = True
    saved.http.cookies.set("SHU_OAUTH2", "fixture-sso", domain="newsso.shu.edu.cn", secure=True)
    saved.save()
    auth = ShuSession(path)
    callback = JWXT_CALLBACK + "?code=fixture"
    index = JWXT_URL + "/jwglxt/xtgl/index_initMenu.html"
    calls = []

    def mock(method, url, **kw):
        calls.append((method, url))
        if url == SCHEDULE_PAGE:
            if not auth.http.cookies.get("JSESSIONID"):
                return response(url, status=302, target=JWXT_CALLBACK.replace("https:", "http:"))
            return response(url, TERM_FORM + b'<select name="xqm"><option value="16" selected></select>')
        if url == JWXT_CALLBACK:
            return response(url, status=302, target=AUTHORIZE)
        if url == AUTHORIZE:
            assert auth.http.cookies.get("SHU_OAUTH2") == "fixture-sso"
            return response(url, status=302, target=callback)
        if url == callback:
            auth.http.cookies.set("JSESSIONID", "fixture-jwxt", domain="jwxt.shu.edu.cn", secure=True)
            return response(url, status=302, target=index.replace("https:", "http:"))
        if url == index:
            return response(url, b"index")
        if url == EXAMS_PAGE:
            return response(url, TERM_FORM + b'<select name="xqm"><option value="12" selected></select>')
        if url == SCHEDULE:
            assert kw["data"]["xqm"] == "16"
            return response(url, {"kbList": []})
        assert url == EXAMS + "?doType=query&gnmkdm=N358105" and kw["data"]["xqm"] == "12"
        return response(url, {"items": [EXAM_DATA], "totalCount": 1, "totalPage": 1, "currentPage": 1})

    with book(auth, mock):
        result = ShuClient(auth).sync()
    assert calls[:5] == [("GET", url) for url in (SCHEDULE_PAGE, JWXT_CALLBACK, AUTHORIZE, callback, index)]
    assert result.lessons == [] and len(result.exams) == 1 and not result.warnings
    assert result.term == ("2026", "16") and result.exam_term == TERM
    reloaded = ShuSession(path)
    reloaded.load()
    assert reloaded.http.cookies.get("JSESSIONID") == "fixture-jwxt"


def test_sso_login_page_only_prompts_for_credentials(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")
    token = base64.urlsafe_b64encode(json.dumps({"redirectUri": JWXT_CALLBACK}).encode()).decode()
    with book(auth, lambda method, url, **kw: response(url, b"login") if "/oauth2/login/" in url else
              response(url, status=302, target="/oauth2/login/" + token)) as req:
        with pytest.raises(LoginRequired, match="统一身份认证"):
            auth._authorize(AUTHORIZE)
    assert req.call_count == 2 and all(call.args[0] == "GET" for call in req.call_args_list)
    assert auth.can_login


def test_second_login_redirect_does_not_restart_renewal(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")
    with (book(auth, lambda method, url, **kw: response(url, status=302, target=JWXT_CALLBACK)),
          patch.object(auth, "renew") as renew):
        with pytest.raises(LoginRequired, match="还没完成"):
            ShuClient(auth).sync(exams_only=True)
    renew.assert_called_once()


@pytest.mark.parametrize("exam_items", [[], [EXAM_DATA]])
def test_both_sync_modes_can_reuse_saved_business_sessions(tmp_path, fake_dpapi, exam_items):
    path = tmp_path / "shu_session.json"
    authorized = ShuSession(path)
    authorized.remember = True
    authorized.http.cookies.set("JSESSIONID", "fixture-jwxt", domain=JWXT_URL[8:], secure=True)
    authorized.save()
    exam_page = EXAMS + "?gnmkdm=N358105&layout=default"
    term_form = b'<input id="xnm_hide" value="2026"><input id="xqm_hide" value="12">'

    def mock(method, url, **kw):
        if method == "GET":
            assert url in (exam_page, SCHEDULE_PAGE)
            return response(url, term_form)
        assert kw["data"]["xnm"] == TERM[0] and kw["data"]["xqm"] == TERM[1]
        if url == SCHEDULE:
            return response(url, SCHEDULE_DATA)
        assert url.startswith(EXAMS + "?doType=query")
        return response(url, {"items": exam_items, "totalCount": len(exam_items),
                              "totalPage": int(bool(exam_items))})

    for exams_only in (False, True):
        restarted = ShuSession(path)
        with book(restarted, mock), patch.object(restarted, "renew") as renew:
            result = ShuClient(restarted).sync(exams_only=exams_only)
            renew.assert_not_called()
        assert restarted.http.cookies.get_dict() == {"JSESSIONID": "fixture-jwxt"}
        assert restarted.device_id == authorized.device_id
        assert result.term == TERM and result.exams == parse_exams(exam_items)
        assert (result.lessons is None) == exams_only
        if not exams_only:
            assert len(result.lessons) == 1


def test_exam_store_isolation_merge_and_safe_errors(tmp_path):
    store = Store(str(tmp_path / "store.json"))
    exams = parse_exams([EXAM_DATA, EXAM_DATA, dict(EXAM_DATA, kssj="未安排")])
    store.set_shu_exams(TERM, exams)
    store.set_exams([{"name": "图论", "start": "2026-12-18T09:00:00", "end": "2026-12-18T11:00:00",
                      "score": "90", "mode": "线上"}])
    store.save()
    store = Store(store.path)
    assert store.get_exams()[0].get("room") is None
    combined = store.get_display_exams()
    assert len(combined) == 1 and combined[0]["score"] == "90" and combined[0]["source"] == "教务 · 学习通"
    now = datetime(2026, 12, 16, 9)
    view = exams_view(combined, now)
    assert view[0]["seat"] == "7" and view[0]["campus"] == "宝山" and view[0]["room"] == "A101"
    assert "还有 2 天" in exam_summary(view)[0]
    assert task_view(store, now)["items"][0]["title"] == "图论"
    store.set_exams([])
    assert len(store.get_display_exams()) == 1
    with pytest.raises(ScheduleError) as caught:
        parse_exams([dict(EXAM_DATA, kssj="<html>private-student</html>")])
    assert "private-student" not in str(caught.value)
    previous = store.get_display_exams()
    with patch("assistant.store.write_private", side_effect=OSError):
        with pytest.raises(OSError):
            store.set_shu_exams(TERM, [])
    assert store.get_display_exams() == previous
    store.set_shu_exams(TERM, [])
    assert store.get_display_exams() == []


def test_cli_uses_background_worker_and_updates_only_shu_cache(tmp_path, capsys):
    from threading import get_ident

    from assistant import shu_cli
    from assistant.shu_client import ShuResult

    calling_thread = get_ident()

    def fetch(client, year, term, *, exams_only):
        assert get_ident() != calling_thread
        assert (year, term) == TERM and exams_only
        return ShuResult(TERM, None, parse_exams([EXAM_DATA]), ())

    args = ["sync", "--year", TERM[0], "--term", TERM[1], "--exams-only", "--no-login"]
    with patch.object(shu_cli, "ROOT", tmp_path), patch.object(ShuClient, "sync", fetch):
        assert shu_cli.main(args) == 0
    assert "考试已更新" in capsys.readouterr().out
    with pytest.raises(SystemExit) as removed:
        shu_cli.main(["sync", "--allow-expired-webvpn"])
    assert removed.value.code == 2
    store = Store(str(tmp_path / "store.json"))
    assert not store.get_exams() and len(store.get_display_exams()) == 1


def test_private_server_response_does_not_escape_exam_failure(tmp_path):
    auth = ShuSession(tmp_path / "shu_session.json")

    def query(method, url, **kw):
        if url == SCHEDULE:
            return response(url, SCHEDULE_DATA)
        assert url.startswith(EXAMS)
        return response(url, {"message": "secret-account", "items": [EXAM_DATA], "totalCount": 2})

    with book(auth, query):
        result = ShuClient(auth).sync(*TERM)
    assert result.lessons and result.exams is None
    assert "secret-account" not in str(result.warnings)
