"""学习通账号离线回归，仅使用临时目录和虚构凭据。"""

import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from assistant.learning_account import LOGIN_GUIDE, DesktopClient, LearningAccount, mask_phone
from assistant.store import Store
from xuexitong_mcp import storage
from xuexitong_mcp.client import AuthResult, URL_BASE, URL_COURSELIST, URL_LOGIN, URL_STUMIDDLE, URL_ANTISPIDER, aes_decrypt

PHONE = "13800001234"
PASSWORD = "dummy-password"
COOKIE = "fictional-cookie"


@unittest.skipUnless(storage.WINDOWS, "Windows DPAPI")
class LearningAccountTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.dict(os.environ, CHAOXING_PHONE="", CHAOXING_PASSWORD=""))
        self.config = self.root / "config.json"
        self.cookies = self.root / "session_cookies.json"
        self.store = Store(str(self.root / "store.json"))
        self.account = LearningAccount(self.root, self.store)
        self.account.restore()

    def fake_login(self, *, success=True, probe_status=200, probe_redirect=False):
        def post(session, url, **kwargs):
            self.assertEqual(url, URL_LOGIN)
            self.assertEqual(aes_decrypt(kwargs["data"]["uname"]), PHONE)
            self.assertEqual(aes_decrypt(kwargs["data"]["password"]), PASSWORD)
            session.cookies.set("_uid", COOKIE, domain=".chaoxing.com")
            return Mock(status_code=200, url=URL_LOGIN, headers={}, text="模拟登录响应", json=lambda: {"status": success, "msg2": PHONE + PASSWORD + COOKIE})

        def get(session, url, **kwargs):
            self.assertEqual(url, URL_BASE)
            return Mock(status_code=probe_status, url=url, text="示例主页",
                        headers={"Location": "https://passport2.chaoxing.com/login"}
                        if probe_redirect else {})

        self.stack.enter_context(patch.object(requests.Session, "post", autospec=True, side_effect=post))
        return self.stack.enter_context(patch.object(requests.Session, "get", autospec=True, side_effect=get))

    def test_sign_in_uses_campus_course_probe_and_persists_session(self):
        def post(session, url, **kwargs):
            self.assertEqual(url, URL_LOGIN)
            session.cookies.set("_uid", COOKIE, domain=".chaoxing.com")
            session.cookies.set("fid", "123", domain=".chaoxing.com")
            return Mock(status_code=200, url=URL_LOGIN, headers={}, text="模拟登录响应", json=lambda: {"status": True})

        def get(session, url, *, allow_redirects, **kwargs):
            if url == URL_BASE:
                return Mock(status_code=200 if allow_redirects else 302, text="学校定制页",
                            url="https://passport2.shu.edu.cn/login" if allow_redirects else url,
                            headers={} if allow_redirects else {"Location": "http://imooc.shu.edu.cn"})
            self.assertEqual(url, URL_COURSELIST)
            self.assertFalse(allow_redirects)
            self.assertEqual(kwargs["params"]["courseFid"], "123")
            return Mock(status_code=200, url=url, headers={}, text="暂无课程")

        with patch.object(requests.Session, "post", autospec=True, side_effect=post) as login, \
                patch.object(requests.Session, "get", autospec=True, side_effect=get) as probe:
            self.assertTrue(self.account.sign_in(PHONE, PASSWORD, False)[0])
        login.assert_called_once()
        probe.assert_called_once()
        self.assertEqual(probe.call_args.args[1], URL_COURSELIST)
        self.assertEqual(storage.read_private(self.cookies), {"_uid": COOKIE, "fid": "123"})
        self.assertTrue(self.account.state()["loggedIn"])

    def test_saved_login_uses_dpapi_and_can_renew_after_restart(self):
        probe = self.fake_login()
        self.assertTrue(self.account.sign_in(PHONE, PASSWORD, True)[0])
        probe.assert_called_once()
        self.assertEqual(storage.read_private(self.config), {"phone": PHONE, "password": PASSWORD})
        self.assertEqual(storage.read_private(self.cookies), {"_uid": COOKIE})
        for path, secret in ((self.config, PASSWORD), (self.cookies, COOKIE)):
            raw = path.read_bytes()
            self.assertIs(json.loads(raw)["protected"], True)
            self.assertNotIn(secret.encode(), raw)
        self.assertEqual(self.account.state()["phone"], "138****1234")
        with patch.dict(os.environ, CHAOXING_PHONE="13900004321", CHAOXING_PASSWORD="env-demo"):
            restored = LearningAccount(self.root, Store(self.store.path))
            restored.restore()
            self.assertTrue(restored.client.ensure_login().ok)
            self.assertEqual(restored.client._load_credentials(), (PHONE, PASSWORD))
            self.assertFalse(restored.state()["usesEnv"])
            self.assertEqual(restored.state()["phone"], "138****1234")
            expired = Mock(status_code=302, url=URL_BASE, text="", headers={
                "Location": "https://passport2.chaoxing.com/login"})
            with patch.object(requests.Session, "get", return_value=expired):
                self.assertTrue(restored.client.ensure_login(force=True).ok)
            self.assertEqual(storage.read_private(self.cookies), {"_uid": COOKIE})

    def test_session_only_replaces_old_password_and_does_not_use_env(self):
        storage.write_private(self.config, {"phone": "13900004321", "password": "old-example"})
        self.fake_login()
        self.assertTrue(self.account.sign_in(PHONE, PASSWORD, False)[0])
        self.assertFalse(self.config.exists())
        self.assertEqual(storage.read_private(self.cookies), {"_uid": COOKIE})
        with patch.dict(os.environ, CHAOXING_PHONE="13900004321", CHAOXING_PASSWORD="env-demo"):
            restored = LearningAccount(self.root, Store(self.store.path))
            restored.restore()
            self.assertTrue(restored.client.ensure_login().ok)
            self.assertEqual(restored.client._load_credentials(), (None, None))
            self.assertFalse(restored.state()["usesEnv"])
            self.assertEqual(restored.state()["phone"], "138****1234")

    def existing_account(self):
        storage.write_private(self.config, {"phone": "13900004321", "password": "old-example"})
        storage.write_private(self.cookies, {"_uid": "old-cookie"})
        self.account.restore()
        return self.account.client, self.config.read_bytes(), self.cookies.read_bytes()

    def assert_original(self, original):
        client, config, cookies = original
        self.assertIs(self.account.client, client)
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(self.cookies.read_bytes(), cookies)
        self.assertEqual(client.session.cookies.get("_uid"), "old-cookie")

    def assert_no_leaks(self, message):
        for sensitive in (PHONE, PASSWORD, COOKIE, "原始响应"):
            self.assertNotIn(sensitive, message)

    def test_server_refusal_with_private_body_leaves_original_bytes(self):
        original = self.existing_account()
        probe = self.fake_login(success=False)
        ok, message = self.account.sign_in(PHONE, PASSWORD, True)
        self.assertFalse(ok)
        self.assertIn("检查手机号和密码", message)
        self.assert_no_leaks(message)
        self.assert_original(original)
        probe.assert_not_called()

    def test_offline_login_returns_fixed_message_and_leaves_original(self):
        original = self.existing_account()
        with patch.object(requests.Session, "post", side_effect=requests.ConnectionError(
                "原始响应" + PHONE + PASSWORD + COOKIE)):
            ok, message = self.account.sign_in(PHONE, PASSWORD, False)
        self.assertFalse(ok)
        self.assertIn("检查网络", message)
        self.assert_no_leaks(message)
        self.assert_original(original)

    def test_login_confirmation_failure_does_not_adopt_candidate(self):
        original = self.existing_account()
        self.fake_login(probe_redirect=True)
        self.assertFalse(self.account.sign_in(PHONE, PASSWORD, True)[0])
        self.assert_original(original)

    def test_storage_failure_rolls_back_credential_files(self):
        original = self.existing_account()
        self.fake_login()
        with patch.object(self.store, "set_learning_account", side_effect=OSError(PASSWORD)):
            ok, message = self.account.sign_in(PHONE, PASSWORD, False)
        self.assertFalse(ok)
        self.assert_no_leaks(message)
        self.assert_original(original)

    def test_environment_indicator_mask_and_logout_survive_restart(self):
        self.existing_account()
        self.fake_login()
        with patch.dict(os.environ, CHAOXING_PHONE=PHONE, CHAOXING_PASSWORD=PASSWORD):
            self.account.restore()
            client = self.account.client
            self.assertTrue(self.account.state()["usesEnv"])
            self.assertTrue(client.ensure_login().ok)
            self.assertEqual(self.account.state()["phone"], "138****1234")
            self.assertTrue(self.account.sign_out()[0])
            self.assertEqual(os.environ["CHAOXING_PASSWORD"], PASSWORD)
            self.assertFalse(self.cookies.exists())
            self.assertFalse(self.config.exists())
            self.assertFalse(client.session.cookies)
            self.assertEqual(client._load_credentials(), (None, None))
            restored = LearningAccount(self.root, Store(self.store.path))
            restored.restore()
            self.assertFalse(restored.state()["loggedIn"])
            self.assertFalse(restored.state()["usesEnv"])
            self.assertTrue(restored.state()["envAvailable"])
            self.assertFalse(restored.can_sync())
        self.assertEqual(mask_phone("1234"), "")

    def test_switch_keeps_personal_todos_and_shu_data(self):
        self.existing_account()
        self.store.add_custom_todo("虚构的个人待办")
        self.store.set_shu_exams(("2026", "3"), [{"name": "虚构教务考试"}])
        self.store.append_timeline({"title": "旧账号私有动态"})
        self.store.set_notices([{"title": "旧账号通知"}])
        self.fake_login()
        self.assertTrue(self.account.sign_in(PHONE, PASSWORD, False)[0])
        self.assertFalse(self.store.timeline())
        self.assertFalse(self.store.get_notices())
        self.assertEqual(self.store.custom_todos()[0]["title"], "虚构的个人待办")
        self.assertEqual(self.store.get_display_exams()[0]["name"], "虚构教务考试")

    def test_9010_verification_buffer_stops_before_refresh_on_exit(self):
        from assistant.app import ScanWorker

        worker = ScanWorker(self.account.client, self.store, Mock(), {}, account=self.account)
        worker.account.verify_captcha = Mock(return_value=True)
        worker.watcher.refresh_tasks = Mock()
        with patch("xuexitong_mcp.tasks.sleep", side_effect=lambda _: setattr(worker, "stopping", True)) as sleep:
            worker.verify_captcha("aB3k")
        sleep.assert_called_once_with(0.1)
        worker.watcher.refresh_tasks.assert_not_called()

    def test_9010_manual_image_and_verification_use_current_session(self):
        from PySide6.QtCore import QUrl
        from assistant.app import ScanWorker
        from assistant.ui.learning_account import LearningAccountBridge

        account = self.account
        client = account.client
        client.session.cookies.set("demo", COOKIE)
        self.store.set_antispider_paused(True)
        worker = ScanWorker(client, self.store, Mock(), {}, account=account)
        bridge = LearningAccountBridge()
        bridge.sync_state(account.state())
        bridge.captcha_requested.connect(worker.fetch_captcha)
        bridge.verify_requested.connect(worker.verify_captcha)
        bridge.clear_requested.connect(worker.clear_captcha)
        worker.captcha_ready.connect(bridge.show_captcha)
        worker.captcha_done.connect(bridge.finish_captcha)
        worker.account_state.connect(bridge.sync_state)
        sleeper = self.stack.enter_context(patch("xuexitong_mcp.tasks.sleep"))
        worker.watcher.refresh_tasks = Mock(side_effect=lambda **kwargs: self.assertEqual(sleeper.call_count, 15))
        page = Mock(status_code=202, url=URL_ANTISPIDER, headers={}, text="【9010】请输入验证码")
        image = Mock(status_code=200, url=URL_STUMIDDLE, headers={}, text="", content=b"\x89PNG\r\n\x1a\nfictional")
        client.session.get = Mock(side_effect=lambda url, **kwargs: page if url == URL_ANTISPIDER else image)
        client.session.post = Mock()
        for body in ("验证码错误", '{"success":false}', "操作异常", "", "<html>错误页</html>"):
            client.session.post.return_value = Mock(status_code=200, text=body, url=URL_STUMIDDLE, headers={})
            self.assertFalse(client.submit_antispider_captcha("1234"))
        client.session.post.reset_mock()
        client.session.post.return_value = Mock(status_code=202, text="【9010】", url=URL_STUMIDDLE, headers={})
        image.content = b"<html>fictional error</html>"
        bridge.get_captcha()
        self.assertFalse(bridge.state["captcha"])
        self.assertIsNone(account._captcha_dir)
        image.content = b"\x89PNG\r\n\x1a\nfictional"
        client.session.get.reset_mock()
        bridge.get_captcha()
        first = Path(QUrl(bridge.state["captcha"]).toLocalFile())
        self.assertTrue(first.is_file())
        for invalid in ("123", "abcdefg", "ab!3", "a b3", "汉字34", "１２３４"):
            bridge.verify(invalid)
            self.assertFalse(account.verify_captcha(invalid))
        client.session.post.assert_not_called()
        bridge.verify("1234")
        self.assertFalse(first.exists())
        self.assertTrue(self.store.antispider_paused)
        worker.watcher.refresh_tasks.assert_not_called()
        self.assertEqual(client.session.get.call_count, 2)
        bridge.get_captcha()
        second = Path(QUrl(bridge.state["captcha"]).toLocalFile())
        self.assertNotEqual(first, second)
        bridge.close_captcha()
        self.assertFalse(second.exists())
        bridge.get_captcha()
        third = Path(QUrl(bridge.state["captcha"]).toLocalFile())
        client.session.post.return_value = Mock(status_code=200, text='{"result": 1}', url=URL_STUMIDDLE, headers={})
        bridge.verify(" aB3k ")
        self.assertEqual(client.session.post.call_args.kwargs["data"]["ucode"], "aB3k")
        self.assertFalse(third.exists())
        self.assertFalse(bridge.state["paused"])
        self.assertFalse(self.store.antispider_paused)
        worker.watcher.refresh_tasks.assert_called_once()
        self.assertAlmostEqual(sum(c.args[0] for c in sleeper.call_args_list), 1.5)
        self.assertIs(account.client, client)

    def test_captcha_closed_during_fetch_discards_late_result(self):
        from assistant.ui.learning_account import LearningAccountBridge
        bridge = LearningAccountBridge()
        bridge.sync_state({"paused": True})
        clear = Mock()
        bridge.clear_requested.connect(clear)
        bridge.get_captcha()
        bridge.close_captcha()
        bridge.get_captcha()
        bridge.show_captcha("file:///fictional.png")
        self.assertTrue(bridge.state["busy"])
        self.assertFalse(bridge.state["captcha"])
        bridge.show_captcha("file:///new.png")
        self.assertEqual(bridge.state["captcha"], "file:///new.png")
        bridge.close_captcha()
        self.assertEqual(clear.call_count, 2)
        self.assertFalse(bridge.state["captcha"])
        self.assertFalse(bridge.state["busy"])

    def test_domain_relogin_updates_desktop_state(self):
        client = DesktopClient(self.root, credentials=(PHONE, PASSWORD))
        client.authenticated = True
        redirected = Mock(url=URL_STUMIDDLE, headers={}, text="用户登录")
        success = Mock(url=URL_STUMIDDLE, headers={}, text="课程页面")
        with patch.object(client, "probe_session", return_value=True) as probe, \
                patch.object(client, "login", return_value=AuthResult(True, "已登录")) as login:
            client.session.get = Mock(side_effect=[redirected, success])
            self.assertIs(client.get(URL_STUMIDDLE), success)
            self.assertTrue(client.authenticated)
            client.session.get = Mock(return_value=redirected)
            with self.assertRaisesRegex(RuntimeError, "重试后仍需登录"):
                client.get(URL_STUMIDDLE)
            self.assertFalse(client.authenticated)
            self.assertEqual(client._login_checked_at, 0)
            self.assertEqual(login.call_count, 2)
            probe.assert_not_called()

    def test_domain_relogin_without_password_does_not_send_login_request(self):
        client = DesktopClient(self.root)
        client.session.cookies.set("demo", COOKIE)
        client.authenticated = True
        client.session.get = Mock(return_value=Mock(url=URL_STUMIDDLE, headers={}, text="用户登录"))
        with patch.object(client.session, "post") as post, \
                patch.object(client, "probe_session", return_value=True) as probe:
            with self.assertRaisesRegex(RuntimeError, "请重新登录学习通"):
                client.get(URL_STUMIDDLE)
        post.assert_not_called()
        probe.assert_not_called()
        self.assertFalse(client.authenticated)

    def test_expired_session_without_password_shows_gui_guide(self):
        self.fake_login()
        self.assertTrue(self.account.sign_in(PHONE, PASSWORD, False)[0])
        rejected = Mock(status_code=503)
        with patch.object(requests.Session, "get", return_value=rejected), \
                patch.object(requests.Session, "post") as post:
            self.assertFalse(self.account.client.ensure_login(force=True).ok)
        post.assert_not_called()
        self.account.note_sync()
        self.assertEqual(self.account.state()["message"], LOGIN_GUIDE)
        self.assertFalse(self.account.state()["loggedIn"])
