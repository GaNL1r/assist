"""加密迁移、只读待办和重试的离线回归测试，不读取真实账号。"""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, call, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistant.snapshot import task_view
from assistant.store import Store
from assistant.watcher import Watcher
from xuexitong_mcp import cli, storage
from xuexitong_mcp.activities import read_activities
from xuexitong_mcp.client import (
    URL_ANTISPIDER, URL_BASE, URL_COURSELIST, URL_STUMIDDLE, AntispiderError,
    AuthResult, ChaoxingClient, HomeworkUnavailable, parse_school_fid,
)
from xuexitong_mcp.tasks import (
    fetch_board,
    issue,
    read_courses,
    read_exams,
    selected_courses,
    task_board,
)

NOW = datetime(2026, 12, 15, 13, 0)
A = {"name": "网络", "courseid": "10", "clazzid": "1", "cpi": "11"}
B = dict(A, clazzid="2")


class TemporaryHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(
            os.environ, {"XXT_HOME": str(self.home), "CHAOXING_PHONE": "", "CHAOXING_PASSWORD": ""}
        )
        env.start()
        self.addCleanup(env.stop)
        self.path = self.home / "store.json"


@unittest.skipUnless(storage.WINDOWS, "Windows DPAPI")
class PrivateFiles(TemporaryHome):
    def test_account_session_settings_and_store_migrate(self):
        from assistant.ui import detail

        data = {
            "config.json": {"phone": 123456, "password": "fictional-pass"},
            "session_cookies.json": {"demo": "fictional-value"},
            "settings.json": {"smtp_pass": "fictional-mail"},
            "store.json": {"schedule_cache": {"lessons": [{"name": "fictional-lesson"}]}},
        }
        for name, obj in data.items():
            (self.home / name).write_text(json.dumps(obj), encoding="utf-8")
        client = ChaoxingClient()
        self.assertEqual(client._load_credentials(), ("123456", "fictional-pass"))
        self.assertEqual(client.session.cookies.get("demo"), "fictional-value")
        with patch.object(detail, "SETTINGS_FILE", self.home / "settings.json"):
            self.assertEqual(detail.load_settings()["smtp_pass"], "fictional-mail")
            detail.save_settings(data["settings.json"])
        self.assertEqual(cli._cached_schedule(), data["store.json"]["schedule_cache"])
        for name, obj in data.items():
            file = self.home / name
            raw = file.read_text(encoding="utf-8")
            self.assertTrue(json.loads(raw)["protected"])
            self.assertNotIn("fictional-", raw)
            self.assertEqual(storage.read_private(file), obj)
        client._save_cookies()
        self.assertEqual(ChaoxingClient().session.cookies.get("demo"), "fictional-value")
        self.assertNotIn(b"fictional-", (self.home / "session_cookies.json").read_bytes())

    def test_migration_failure_does_not_overwrite(self):
        original = b'{"demo": "fictional"}'
        for func in ("_protect", "_unprotect"):
            self.path.write_bytes(original)
            with patch.object(storage, func, side_effect=OSError("fictional")):
                with self.assertRaises(storage.StorageError) as cm:
                    storage.read_private(self.path)
                self.assertNotIn("fictional", str(cm.exception))
                self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.home.glob("*.tmp")), [])

    def test_corrupt_cross_user_and_failed_replace(self):
        storage.write_private(self.path, {"counter": 1})
        original = self.path.read_bytes()
        with (
            patch.object(storage, "_unprotect", side_effect=OSError()),
            self.assertRaises(storage.StorageError),
        ):
            Store(self.path)
        with patch.object(os, "replace", side_effect=OSError()), self.assertRaises(OSError):
            storage.write_private(self.path, {"counter": 2})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.home.glob("*.tmp")), [])
        bad = b'{"protected": true, "data": "bad"}'
        self.path.write_bytes(bad)
        with self.assertRaises(storage.StorageError):
            Store(self.path)
        self.assertEqual(self.path.read_bytes(), bad)

    def test_configure_is_local_and_no_plaintext(self):
        out = io.StringIO()
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="12345"),
            patch("getpass.getpass", return_value="fictional-pass"),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(cli.cmd_configure(None), 0)
        self.assertNotIn("fictional-pass", out.getvalue())
        self.assertNotIn(b"fictional-pass", (self.home / "config.json").read_bytes())
        self.assertEqual(ChaoxingClient()._load_credentials(), ("12345", "fictional-pass"))

    def test_settings_do_not_return_saved_smtp_secret_to_qml(self):
        from assistant.ui.detail_bridge import DetailBridge

        save = Mock(return_value=(True, "已保存"))
        bridge = DetailBridge(settings={"smtp_pass": "fictional-mail"}, save_cb=save)
        self.assertNotIn("smtp_pass", bridge.settings)
        self.assertTrue(bridge.settings["smtp_configured"])
        bridge.saveSettings({"smtp_pass": None})
        self.assertEqual(save.call_args.args[0]["smtp_pass"], "fictional-mail")
        bridge.saveSettings({"smtp_pass": ""})
        self.assertFalse(bridge.settings["smtp_configured"])

    def test_status_migrates_and_refuses_unrecognized_config(self):
        path = self.home / "config.json"
        original = b'{"unrelated":true}'
        path.write_bytes(original)
        with self.assertRaises(storage.StorageError):
            storage.read_private(path)
        self.assertEqual(original, path.read_bytes())
        path.write_text('{"phone":"12345", "password":"fictional-pass"}', encoding="utf8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["status", "--json"]), 0)
        self.assertTrue(json.loads(out.getvalue())["config"])
        self.assertNotIn("fictional-pass", out.getvalue())
        self.assertNotIn(b"fictional-pass", path.read_bytes())


class FakeClient(ChaoxingClient):
    def __init__(self):
        super().__init__()
        self.fail = False
        self.refreshed = False
        self.logged_in = True
        self.calls = []

    def ensure_login(self, force=False):
        return AuthResult(self.logged_in, "模拟登录")

    def get(self, *args, **kwargs):
        raise TimeoutError("do-not-include-in-report")

    def fetch_schedule_full(self, refresh=False):
        return {"lessons": [{"name": A["name"]}]}

    def fetch_notices(self, limit=30):
        return []

    def fetch_materials_recursive(self, *args, **kwargs):
        return []

    def fetch_courses(self, refresh=False):
        self.refreshed = refresh
        return [A, B]

    def fetch_homework(self, c, refresh=False):
        self.calls.append((c["clazzid"], refresh))
        if self.fail and c == B:
            raise TimeoutError("do-not-include-in-report")
        return {
            "items": [
                {"title": "题一", "status": "未提交", "url": ""},
                {"title": "题二", "status": "待批阅", "url": ""},
            ]
        }

    def fetch_activity_list(self, c, source):
        if c == A:
            return {"data": []}
        if source == "课堂活动":
            if self.fail:
                raise TimeoutError("do-not-include-in-report")
            return {
                "data": {
                    "activeList": [
                        {"name": "课堂讨论", "id": 9, "status": 1},
                        {"name": "旧活动", "id": 5, "status": 2},
                    ]
                }
            }
        return {
            "data": {
                "taskList": [
                    {"id": "9", "name": "任务甲", "planCount": 4, "planFinishCount": 2},
                    {"id": "10", "name": "任务乙", "taskStudyProgress": 1},
                ]
            }
        }

    def fetch_exams(self):
        if self.fail:
            raise TimeoutError("do-not-include-in-report")
        return [
            ["", "期末", "2026-12-16 10:00 至 2026-12-16 12:00", "120", "未开始", "未交", "---", ""]
        ]

    def fetch_chapters(self, c, with_nodes=False):
        if self.fail and c == B:
            raise ValueError("do-not-include-in-report")
        return {"progress": (2, 3) if c == B else (3, 3)}


class TaskTests(TemporaryHome):
    def setUp(self):
        super().setUp()
        sleeper = patch("xuexitong_mcp.tasks.sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def test_other_platforms_never_persist_new_credentials(self):
        with patch.object(storage, "WINDOWS", False):
            for name in ("config.json", "session_cookies.json", "settings.json"):
                with self.assertRaises(storage.StorageError):
                    storage.write_private(self.home / name, {"smtp_pass": "fictional"})
                self.assertFalse((self.home / name).exists())
            storage.write_private(self.path, {"version": 1})
            self.assertEqual(storage.read_private(self.path), {"version": 1})

    def test_board_order_duplicates_24h_boundary_and_unknown(self):
        hw = [
            {"course": "网络", "title": title, "deadline_dt": due}
            for title, due in [
                ("逾期", NOW - timedelta(seconds=1)),
                ("限时", NOW + timedelta(days=1)),
                ("限时", NOW + timedelta(days=1)),
                ("无截止", None),
                ("稍后", NOW + timedelta(days=1, seconds=1)),
            ]
        ]
        exams = [
            {"name": "进行中", "start": NOW - timedelta(hours=1), "end": NOW + timedelta(hours=1)},
            {"name": "已答", "start": NOW, "end": NOW + timedelta(hours=2), "answer": "已交"},
        ]
        b = task_board(hw, exams, [], [], NOW)
        self.assertEqual(
            [r["title"] for r in b["items"]], ["进行中", "限时", "稍后", "无截止", "逾期"]
        )
        self.assertEqual(b["urgent"], 2)
        self.assertTrue(b["complete"])

    def test_deadline_pacing_only_before_real_requests(self):
        client = FakeClient()
        third = dict(A, clazzid="3")
        client.fetch_homework = Mock(return_value={"items": []})
        client.fetch_deadline_overview(courses=[A, B, third], scanned={"10|2": {"items": []}})
        self.assertEqual(client.fetch_homework.call_args_list, [call(A), call(third)])
        self.assertEqual(self.sleep.call_args_list, [call(0.8)])
        self.sleep.reset_mock()
        client.fetch_deadline_overview(courses=[A, B], scanned={"10|1": None, "10|2": {"items": []}})
        self.sleep.assert_not_called()
        client._hw_cache[(A["courseid"], A["clazzid"])] = (time.time(), {"items": []})
        client.fetch_deadline_overview(courses=[A, B])
        self.sleep.assert_not_called()
        client.fetch_deadline_overview(courses=[A, B], refresh=True)
        self.sleep.assert_called_once_with(0.8)

    def test_deadline_detail_pacing_skips_submitted_and_missing_links(self):
        client = FakeClient()
        client.get = Mock(return_value=Mock(text="作业详情"))
        items = [{"title": title, "status": status, "url": url} for title, status, url in (
            ("甲", "未交", "https://example.invalid/a"), ("乙", "待批阅", "https://example.invalid/b"),
            ("丙", "未交", ""), ("丁", "未交", "https://example.invalid/d"))]
        client.fetch_deadline_overview(courses=[A], scanned={"10|1": {"items": items}})
        self.assertEqual(client.get.call_count, 2)
        self.sleep.assert_called_once_with(0.4)
        self.sleep.reset_mock()
        client.get.reset_mock()
        with self.assertRaises(InterruptedError):
            client.fetch_deadline_overview(courses=[A], scanned={"10|1": {"items": items}},
                                           stop_check=lambda: self.sleep.called)
        self.sleep.assert_called_once_with(0.1)
        client.get.assert_called_once_with("https://example.invalid/a")

    def test_activity_pacing_and_stop_during_wait(self):
        client = FakeClient()
        client.fetch_activity_list = Mock(return_value={"data": []})
        read_activities(client, [A, B, dict(A, clazzid="3")])
        self.assertEqual(self.sleep.call_args_list, [call(0.4), call(0.4)])
        self.sleep.reset_mock()
        client.fetch_activity_list.reset_mock()
        with self.assertRaises(InterruptedError):
            read_activities(client, [A, B], lambda: self.sleep.called)
        self.sleep.assert_called_once_with(0.1)
        self.assertEqual(client.fetch_activity_list.call_count, 2)
        self.sleep.reset_mock()
        with self.assertRaises(InterruptedError):
            client.fetch_deadline_overview(courses=[A, B], stop_check=lambda: self.sleep.called)
        self.sleep.assert_called_once_with(0.1)
        self.assertEqual(client.calls, [("1", False)])

    def test_manual_refresh_skips_progress_even_on_first_use_and_releases_pause(self):
        client = FakeClient()
        store = Store(self.path)
        watcher = Watcher(client, store)
        watcher.refresh_progress = Mock()
        store.set_antispider_paused(True)
        watcher.refresh_tasks()
        self.assertFalse(store.antispider_paused)
        self.assertFalse(store.progress_date)
        store.set_progress([{"course": "示例", "done": 1, "total": 2}])
        original = store.get_progress()
        watcher.refresh_tasks()
        watcher.refresh_progress.assert_not_called()
        self.assertEqual(store.get_progress(), original)

    def test_partial_and_retry(self):
        client = FakeClient()
        watcher = Watcher(client, Store(self.path))
        with patch("assistant.watcher.time.sleep"):
            watcher.refresh_progress()
            watcher.refresh_tasks()
            self.assertTrue(client.refreshed)
            self.assertEqual(client.calls, [("1", True), ("2", True)])
            self.assertTrue(task_view(watcher.store, NOW)["complete"])
            client.fail = True
            watcher.refresh_tasks()
            watcher.refresh_progress(force=True)
            watcher.store.save()
            view = task_view(Store(self.path), NOW)
            self.assertFalse(view["complete"])
            self.assertIn("班级 2", view["warning"])
            self.assertNotIn("do-not-include", str(view))
            self.assertEqual(view["counts"], {"作业": 2, "考试": 1, "活动": 2, "任务点": 1, "待办": 0})
            self.assertEqual(
                sorted(r["title"] for r in view["items"] if r["stale"]),
                sorted(["题一", "期末", "课堂讨论", "还剩 1 个任务点"]),
            )
            self.assertEqual(len(watcher.fresh_deadlines), 1)
            client.fail = False
            watcher.refresh_tasks()
            watcher.refresh_progress(force=True)
            recovered = task_view(watcher.store, NOW)
            self.assertTrue(recovered["complete"])
            self.assertFalse(any(r["stale"] for r in recovered["items"]))
            watcher.store.ignore_hw("网络", "题一")
            self.assertEqual(task_view(watcher.store, NOW)["counts"]["作业"], 0)

    def test_failed_login_and_empty_courses(self):
        client = FakeClient()
        watcher = Watcher(client, Store(self.path))
        self.assertFalse(task_view(watcher.store, NOW)["complete"])
        client.logged_in = False
        watcher.scan_once()
        self.assertIn("登录", task_view(watcher.store, NOW)["warning"])
        client.fetch_courses = list
        self.assertIn("课程列表", fetch_board(client)["warning"])

    def test_complete_empty_invalid_rows_and_cancel(self):
        store = Store(self.path)
        store.set_deadlines([{"course": "网络", "title": "旧作业"}])
        store.set_deadlines([], [issue("作业", A)])
        self.assertTrue(store.get_deadlines()[0]["stale"])
        store.set_deadlines([])
        store.set_exams([])
        store.set_progress([])
        store.set_activities([], [])
        view = task_view(store, NOW)
        self.assertTrue(view["complete"])
        self.assertEqual(view["items"], [])
        client = FakeClient()
        client.fetch_activity_list = lambda c, s: (
            {"data": [None, {"id": 1, "name": "讨论", "status": 1}]}
            if s == "课堂活动"
            else {"success": False}
        )
        rows, issues = read_activities(client, [A])
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(issues), 2)
        with self.assertRaises(InterruptedError):
            read_activities(client, [A], lambda: True)

    def test_detail_failure_and_empty_course_list_warning(self):
        client = FakeClient()
        client.fetch_homework = lambda c: {
            "items": [{"status": "未交", "title": "待交", "url": "https://example.invalid"}]
        }
        board = fetch_board(client)
        self.assertEqual(board["counts"]["作业"], 2)
        self.assertIn("作业详情", board["warning"])
        self.assertNotIn("do-not-include", str(board))
        self.assertNotIn("example.invalid", str(board))

    def test_school_id_from_base_page_and_course_query(self):
        for page in ('var fid="123";', "var fid = '123'", 'const fid = 123;',
                     '{"fid": "123"}', '{"fid":123,"other":4}'):
            with self.subTest(page=page):
                self.assertEqual(parse_school_fid(page), "123")
        self.assertEqual(parse_school_fid('var siteFid=12; var fid="34a"; ?fid=56'), "")
        client = ChaoxingClient()
        client._base_html = '<script>var fid="123";</script>'
        response = Mock(status_code=200, url=URL_COURSELIST, headers={})
        response.text = ('<a href="stucoursemiddle?courseid=10&clazzid=1&cpi=11">'
                         '<span class="course-name" title="网络"></span></a>')
        client.get = Mock(return_value=response)
        courses, problems = read_courses(client)
        self.assertEqual(problems, [])
        self.assertEqual([c["name"] for c in courses], ["网络"])
        self.assertEqual(client.get.call_args.kwargs["params"]["courseFid"], "123")

    def test_course_query_prefers_numeric_cookie_on_campus(self):
        for fid, space_fid, expected in (("300", "400", "300"), ("bad#id", "400", "400")):
            with self.subTest(fid=fid, space_fid=space_fid):
                client = ChaoxingClient()
                client.session.cookies.set("fid", "999", domain=".shu.edu.cn")
                client.session.cookies.set("fid", fid, domain=".chaoxing.com")
                client.session.cookies.set("spaceFid", space_fid, domain=".chaoxing.com")
                client._base_html = 'var fid="123";'
                client.session.get = Mock(side_effect=self.campus_course_response)
                courses, problems = read_courses(client)
                self.assertEqual(problems, [])
                self.assertEqual([row["name"] for row in courses], ["示例课程"])
                self.assertEqual(client.session.get.call_args.args, (URL_COURSELIST,))
                self.assertEqual(client.session.get.call_args.kwargs["params"]["courseFid"], expected)
                self.assertFalse(client.session.get.call_args.kwargs["allow_redirects"])

    @staticmethod
    def campus_course_response(url, *, allow_redirects, **kwargs):
        """模拟校内主页转站，超星课程接口仍认当前会话。"""
        if url == URL_BASE:
            if allow_redirects:
                return Mock(status_code=200, url="https://passport2.shu.edu.cn/login", headers={},
                            text="学校定制页")
            return Mock(status_code=302, url=url, headers={"Location": "http://imooc.shu.edu.cn"}, text="")
        assert url == URL_COURSELIST
        return Mock(status_code=200, url=url, headers={}, text=(
            '<a href="stucoursemiddle?courseid=10&clazzid=1&cpi=11">'
            '<span class="course-name" title="示例课程"></span></a>'))

    def test_campus_session_probe_reuses_course_list_without_login(self):
        client = ChaoxingClient()
        client.session.cookies.set("fid", "123", domain=".chaoxing.com")
        client.session.get = Mock(side_effect=self.campus_course_response)
        with patch.object(client, "login") as login:
            self.assertTrue(client.ensure_login(force=True).ok)
            self.assertEqual(len(client.fetch_courses()), 1)
            self.assertEqual(read_courses(client)[1], [])
        login.assert_not_called()
        client.session.get.assert_called_once_with(
            URL_COURSELIST, params=client._course_list_params("123"),
            allow_redirects=False, timeout=client.timeout)

    def test_probe_rejects_campus_redirect_and_non_course_responses(self):
        client = ChaoxingClient()
        client.session.get = Mock(side_effect=self.campus_course_response)
        self.assertFalse(client.probe_session())
        client.session.get.assert_called_once_with(URL_BASE, params=None,
                                                   allow_redirects=False, timeout=client.timeout)
        client.session.cookies.set("fid", "123", domain=".chaoxing.com")
        for status, url, text in ((200, "https://passport2.shu.edu.cn/login?demo=1", "学校定制页"),
                                  (403, URL_COURSELIST, "暂无课程"),
                                  (200, URL_COURSELIST, "服务暂不可用")):
            with self.subTest(status=status, url=url):
                client.session.get = Mock(return_value=Mock(status_code=status, url=url, text=text, headers={}))
                with patch.object(client, "login", return_value=AuthResult(False, "示例")) as login:
                    self.assertFalse(client.ensure_login(force=True).ok)
                    login.assert_called_once_with()
        client.session.get = Mock(return_value=Mock(status_code=200, url=URL_COURSELIST,
                                                     headers={}, text="暂无课程"))
        self.assertTrue(client.probe_session())

    def test_9010_real_session_hook_scopes_page_and_rejects_business_redirect(self):
        client = ChaoxingClient(load_saved_session=False)
        path = self.home / "captcha.png"
        landing = URL_STUMIDDLE + "?demo=1"
        for status, location, ok in ((200, "", True), (202, "", True), (302, landing, True),
                                     (302, URL_ANTISPIDER, False), (302, "?retry=1", False),
                                     (302, "https://passport2.shu.edu.cn/login", False), (302, "", False)):
            with self.subTest(status=status, location=location):
                def send(request, **kwargs):
                    response = requests.Response()
                    response.request, response.url = request, request.url
                    response._content_consumed = True
                    response._content = b""
                    if request.url == URL_ANTISPIDER:
                        response.status_code = status
                        if location:
                            response.headers["Location"] = location
                    elif request.url == URL_STUMIDDLE:
                        response.status_code = 302
                        response.headers["Location"] = URL_ANTISPIDER
                    else:
                        self.assertIn("processVerifyPng.ac", request.url)
                        response.status_code = 200
                        response._content = b"GIF89aexample"
                    return response

                with patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send) as transport:
                    self.assertIs(client.fetch_antispider_captcha(str(path)), ok)
                    self.assertEqual(transport.call_count, 2 if ok else 1)
                    self.assertEqual(path.exists(), ok)
                    if ok:
                        path.unlink()
                    with self.assertRaises(AntispiderError):
                        client.get(URL_STUMIDDLE)
                    self.assertEqual(transport.call_count, 3 if ok else 2)
                    with self.assertRaises(AntispiderError):
                        client.session.get(URL_ANTISPIDER, allow_redirects=False)

    def test_9010_real_session_submit_redirects_do_not_follow(self):
        landing = URL_STUMIDDLE + "?demo=1"
        for status, location, ok in ((301, landing, True), (302, landing, True), (303, "/visit/demo", True),
                                     (302, URL_ANTISPIDER, False), (302, "/antispiderShowVerify.ac", False),
                                     (302, "https://passport2.chaoxing.com/login", False),
                                     (303, "https://passport2.shu.edu.cn/login", False),
                                     (302, "", False), (307, landing, False)):
            with self.subTest(status=status, location=location):
                client = ChaoxingClient(load_saved_session=False)
                client.session.cookies.set("demo", "example")

                def send(request, **kwargs):
                    self.assertEqual(request.method, "POST")
                    response = requests.Response()
                    response.request, response.url = request, request.url
                    response.status_code = status
                    response._content, response._content_consumed = b"", True
                    if location:
                        response.headers["Location"] = location
                    return response

                with patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send) as transport:
                    self.assertIs(client.submit_antispider_captcha("aB3k"), ok)
                    transport.assert_called_once()
                if storage.WINDOWS:
                    self.assertEqual(Path(client.cookie_file).exists(), ok)
                    Path(client.cookie_file).unlink(missing_ok=True)

    def test_9010_cold_session_initializes_page_and_keeps_host_cookie(self):
        client = ChaoxingClient(load_saved_session=False)
        jar = client.session.cookies
        jar.set("JSESSIONID", "shared-demo", domain=".chaoxing.com")
        path = self.home / "image.png"
        calls = []

        def send(request, **kwargs):
            calls.append(request.url)
            response = requests.Response()
            response.request = request
            response.url = request.url
            response.status_code = 200
            if request.url == URL_ANTISPIDER:
                response.status_code = 202
                response._content = "【9010】请输入验证码".encode()
                jar.set("JSESSIONID", "host-demo", domain="mooc1.chaoxing.com")
            else:
                self.assertIn("JSESSIONID=host-demo", request.headers["Cookie"])
                self.assertEqual(request.headers["Referer"], URL_ANTISPIDER)
                response._content = b"\x89PNG\r\n\x1a\nexample" if request.method == "GET" else b'{"result":1}'
            return response

        with patch.object(requests.adapters.HTTPAdapter, "send", side_effect=send):
            self.assertTrue(client.fetch_antispider_captcha(str(path)))
            self.assertIs(client.session.cookies, jar)
            self.assertEqual(jar.get("JSESSIONID", domain="mooc1.chaoxing.com"), "host-demo")
            self.assertTrue(client.submit_antispider_captcha("aB3k"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0], URL_ANTISPIDER)
        self.assertTrue(calls[1].startswith("https://mooc1.chaoxing.com/processVerifyPng.ac?t="))
        self.assertEqual(path.read_bytes(), b"\x89PNG\r\n\x1a\nexample")

    def test_9010_captcha_image_allowlist_and_login_redirects(self):
        client = ChaoxingClient(load_saved_session=False)
        page = Mock(status_code=200, url=URL_ANTISPIDER, headers={}, text="验证页")
        image = Mock(status_code=200, url=URL_STUMIDDLE, headers={}, text="")
        path = self.home / "image.png"
        for prefix in (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"<html>", b"", b"GIF00a"):
            with self.subTest(prefix=prefix):
                image.content = prefix + b"example"
                client.session.get = Mock(side_effect=[page, image])
                ok = client.fetch_antispider_captcha(str(path))
                self.assertEqual(ok, prefix not in (b"<html>", b"", b"GIF00a"))
                self.assertEqual(path.exists(), ok)
                if ok:
                    self.assertEqual(path.read_bytes(), image.content)
                    path.unlink()
                for call in client.session.get.call_args_list:
                    self.assertFalse(call.kwargs["allow_redirects"])
        login = Mock(status_code=302, url=URL_ANTISPIDER, text="",
                     headers={"Location": "https://passport2.chaoxing.com/login"})
        for responses in ([login], [page, login]):
            client.session.get = Mock(side_effect=responses)
            self.assertFalse(client.fetch_antispider_captcha(str(path)))
            self.assertEqual(client.session.get.call_count, len(responses))
            self.assertFalse(path.exists())

    def test_9010_captcha_input_and_json_result(self):
        client = ChaoxingClient()
        client.session.post = Mock()
        for code in ("abc", "1234567", "ab-3", "a b3", "中文12", "１２３４"):
            self.assertFalse(client.submit_antispider_captcha(code))
        client.session.post.assert_not_called()
        for code, body, expected in (("aB3k", '{"result": 1}', True),
                                     ("1234", '{"status": true}', True),
                                     ("aB3k5Z", '{"success": 1}', True),
                                     ("aB3k5", '{"result": 1.0}', False),
                                     ("1234", '{"result": "1"}', False),
                                     ("1234", '{"result": 2}', False),
                                     ("1234", '{"result": 0}', False),
                                     ("1234", '{"status": false}', False)):
            with self.subTest(body=body):
                client.session.post.return_value = Mock(status_code=200, text=body, url=URL_STUMIDDLE, headers={})
                self.assertIs(client.submit_antispider_captcha(code), expected)
                self.assertEqual(client.session.post.call_args.kwargs["data"]["ucode"], code)

    def test_9010_precedes_login_and_query_parsing(self):
        client = ChaoxingClient()
        client.login = Mock()
        for method in ("get", "post"):
            for status, url, location, body in (
                (302, URL_STUMIDDLE, "/antispiderShowVerify.ac", ""),
                (200, URL_ANTISPIDER, "", ""),
                (202, URL_STUMIDDLE, "", "【9010】操作异常"),
                (200, URL_STUMIDDLE, "", "用户登录 9010 请输入验证码"),
            ):
                with self.subTest(method=method, status=status):
                    response = Mock(status_code=status, url=url, headers={"Location": location}, text=body)
                    transport = Mock(return_value=response)
                    setattr(client.session, method, transport)
                    with self.assertRaisesRegex(AntispiderError, "9010"):
                        getattr(client, method)(URL_STUMIDDLE)
                    transport.assert_called_once()
        client.login.assert_not_called()
        response = Mock(status_code=202, url=URL_STUMIDDLE, headers={}, text="稍后再试")
        client.session.get = Mock(return_value=response)
        self.assertIs(client.get(URL_STUMIDDLE), response)
        response.status_code = 200
        response.text = "第 9010 题：验证码的用途"
        self.assertIs(client.get(URL_STUMIDDLE), response)

    def test_9010_stops_redirect_before_follow_and_preserves_cli_exit_code(self):
        client = ChaoxingClient()
        response = Mock(url=URL_STUMIDDLE, headers={"Location": URL_ANTISPIDER})
        with self.assertRaises(AntispiderError):
            client.session.hooks["response"][0](response)
        response.close.assert_called_once()
        client.session.get = Mock(return_value=Mock(status_code=302, url=URL_STUMIDDLE,
                                                    headers={"Location": URL_ANTISPIDER}, text=""))
        with self.assertRaises(AntispiderError):
            client.download_material(A, 1, str(self.home))
        with patch.object(cli, "_client", return_value=client), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["tasks", "--all-courses"]), 3)

    def test_9010_first_course_stops_scan_refresh_and_deadlines(self):
        for mode in ("scan", "refresh", "deadlines"):
            with self.subTest(mode=mode):
                store = Store(self.home / (mode + ".json"))
                client = FakeClient()
                watcher = Watcher(client, store)
                watcher.refresh_tasks()
                old = store.get_deadlines()
                client.fetch_homework = Mock(side_effect=AntispiderError())
                for name in ("fetch_materials_recursive", "fetch_chapters", "fetch_exams",
                             "fetch_notices", "fetch_activity_list"):
                    setattr(client, name, Mock())
                if mode == "deadlines":
                    with self.assertRaises(AntispiderError):
                        client.fetch_deadline_overview(courses=[A, B], issues=[])
                else:
                    if mode == "scan":
                        self.assertEqual(watcher.scan_once(full=True), [])
                    else:
                        watcher.refresh_tasks()
                    self.assertTrue(store.antispider_paused)
                    self.assertEqual(store.get_deadlines(), old)
                    self.assertTrue(store.course_state(watcher._cid(A))["homework_open"])
                    self.assertEqual(len(store.task_issues()), 1)
                    self.assertIn("设置 → 学习通账号", task_view(store, NOW)["warning"])
                    store.save()
                    restarted = Watcher(client, Store(store.path))
                    restarted.scan_once(full=True)
                    self.assertTrue(restarted.store.antispider_paused)
                client.fetch_homework.assert_called_once()
                self.assertEqual(client.fetch_homework.call_args.args[0], A)
                for name in ("fetch_materials_recursive", "fetch_chapters", "fetch_exams",
                             "fetch_notices", "fetch_activity_list"):
                    getattr(client, name).assert_not_called()

    def test_9010_late_failure_rolls_back_cache_and_manual_retry_recovers(self):
        store = Store(self.path)
        client = FakeClient()
        watcher = Watcher(client, store)
        watcher.refresh_tasks()
        old = store.get_deadlines()
        client.fetch_homework = Mock(return_value={"items": []})
        client.fetch_exams = Mock(side_effect=AntispiderError())
        with patch("assistant.watcher.time.sleep"):
            watcher.refresh_tasks()
            client.fetch_exams.assert_called_once()
            self.assertTrue(store.antispider_paused)
            self.assertEqual(store.get_deadlines(), old)
            self.assertEqual(watcher.fresh_deadlines, [])
            self.assertFalse(store.last_scan)
            client.fetch_exams = Mock(return_value=[])
            watcher.refresh_tasks()
            self.assertFalse(store.antispider_paused)
            self.assertEqual(store.get_deadlines(), [])

    def test_9010_in_details_materials_and_activities_propagates(self):
        client = FakeClient()
        client.fetch_homework = Mock(return_value={"items": [{"title": "示例", "status": "未交",
                                                               "url": "https://example.invalid"}]})
        client.get = Mock(side_effect=AntispiderError())
        with self.assertRaises(AntispiderError):
            client.fetch_deadline_overview(courses=[A, B])
        client.fetch_homework.assert_called_once()
        client.fetch_materials = Mock(side_effect=AntispiderError())
        with self.assertRaises(AntispiderError):
            ChaoxingClient.fetch_materials_recursive(client, A, "")
        client.fetch_activity_list = Mock(side_effect=AntispiderError())
        with self.assertRaises(AntispiderError):
            read_activities(client, [A, B])
        client.fetch_activity_list.assert_called_once()

    def test_domain_login_redirect_forces_login_even_if_other_domain_is_valid(self):
        for method in ("get", "post"):
            with self.subTest(method=method):
                client = ChaoxingClient()
                redirect = Mock(url=URL_STUMIDDLE, headers={"Location": "https://passport2.chaoxing.com/login"}, text="")
                success = Mock(url=URL_STUMIDDLE, headers={}, text="课程页面")
                transport = Mock(side_effect=[redirect, success])
                setattr(client.session, method, transport)
                with patch.object(client, "probe_session", return_value=True) as probe, \
                        patch.object(client, "login", return_value=AuthResult(True, "示例")) as login:
                    self.assertIs(getattr(client, method)(URL_STUMIDDLE), success)
                probe.assert_not_called()
                login.assert_called_once_with()
                self.assertEqual(transport.call_count, 2)
                self.assertEqual(transport.call_args_list[0], transport.call_args_list[1])

    def test_relogin_failure_or_second_redirect_never_returns_login_page(self):
        for method in ("get", "post"):
            for login_ok in (False, True):
                with self.subTest(method=method, login_ok=login_ok):
                    client = ChaoxingClient()
                    client._login_checked_at = 123
                    redirect = Mock(url=URL_STUMIDDLE, headers={}, text="用户登录 · fictional-sensitive-body")
                    transport = Mock(return_value=redirect)
                    setattr(client.session, method, transport)
                    with patch.object(client, "probe_session", return_value=True) as probe, \
                            patch.object(client, "login", return_value=AuthResult(login_ok, "fictional-sensitive-result")) as login:
                        with self.assertRaisesRegex(RuntimeError, "登录态失效且重新登录失败") as error:
                            getattr(client, method)(URL_STUMIDDLE)
                    self.assertNotIn("fictional-sensitive", str(error.exception))
                    probe.assert_not_called()
                    login.assert_called_once_with()
                    self.assertEqual(transport.call_count, 2 if login_ok else 1)
                    self.assertEqual(client._login_checked_at, 0)

    def test_login_redirect_matches_school_passport_location_and_landing(self):
        client = ChaoxingClient()
        target = "https://passport2.shu.edu.cn/login?demo=1"
        self.assertTrue(client._is_login_redirect(Mock(url=URL_BASE, headers={"Location": target}, text="")))
        self.assertTrue(client._is_login_redirect(Mock(url=target, headers={}, text="学校定制页")))
        self.assertFalse(client._is_login_redirect(Mock(url=URL_BASE,
                                                        headers={"Location": "http://imooc.shu.edu.cn"}, text="")))

    def test_term_classes_override_same_name_and_keep_unidentified_lessons(self):
        old = dict(A, courseid="20", clazzid="3")
        other = dict(A, courseid="30", clazzid="4", name="英语（上）")
        lessons = [{"name": "网络", "courseId": 10, "classId": 1}, {"name": "网络"},
                   {"name": "英语", "courseId": ""}]
        self.assertEqual(selected_courses([A, B, old, other], lessons=lessons), [A, other])
        self.assertEqual(selected_courses([A, B, old], lessons=[{"courseId": 10}]), [A, B])
        store = Store(self.path)
        client = FakeClient()
        client.fetch_schedule_full = Mock(return_value={"lessons": lessons})
        watcher = Watcher(client, store)
        with patch("assistant.watcher.time.sleep"):
            watcher.scan_once()
            watcher.refresh_tasks()
        self.assertEqual(client.calls, [("1", False), ("1", True)])
        self.assertEqual([r["key"] for r in store.get_progress()], ["10|1"])
        self.assertEqual(task_view(store, NOW)["counts"]["作业"], 1)
        self.assertEqual(store.get_activities(), [])

    def test_keyboard_and_click_are_one_card_and_invalid_cards_stay_separate(self):
        client = ChaoxingClient()
        client.fetch_course_page = Mock(return_value='<input id="workEnc" value="demo">')
        response = Mock()
        client.get = Mock(return_value=response)
        response.text = ('<li onclick="goTask(this);" data="#correct" '
                         'onkeydown="if(event.keyCode == 13){goTask(this);}">'
                         '<p class="overHidden2 fl">例题</p><p class="status fl">未交</p></li>')
        result = client.fetch_homework(A)
        self.assertEqual(len(result["items"]), 1)
        self.assertFalse(result.get("partial"))
        response.text = '<li onclick="goTask(this);" data="#wrong"></li>' + response.text
        result = client.fetch_homework(A, refresh=True)
        self.assertTrue(result["partial"])
        self.assertEqual([item["url"] for item in result["items"]], ["#correct"])

    def test_real_parsers_distinguish_empty_malformed_and_partial(self):
        client = ChaoxingClient()
        response = Mock()
        client.get = Mock(return_value=response)
        client.fetch_course_page = Mock(return_value='<input id="workEnc" value="demo">')
        response.text = "<div>暂无作业</div>"
        self.assertEqual(client.fetch_homework(A)["items"], [])
        response.text = "<p>暂无考试</p>"
        self.assertEqual(read_exams(client), ([], []))
        response.text = "<div>暂无符合条件的考试</div>"
        self.assertEqual(read_exams(client), ([], []))
        response.text = '<script>var empty="暂无符合条件的考试";</script><p>出错</p>'
        self.assertTrue(read_exams(client)[1])
        response.text = "<html>请登录</html>"
        with self.assertRaises(ValueError):
            client.fetch_homework(A, refresh=True)
        self.assertTrue(read_exams(client)[1])
        response.text = '<th>考试名称</th><tr class="newClass"><td>新格式</td></tr>'
        self.assertTrue(read_exams(client)[1])
        response.text = (
            '<li onclick="goTask(this);" data="#"><p class="overHidden2 fl">'
            '例题</p><p class="status fl">未交</p></li>'
            '<li onclick="goTask(this);">无法识别</li>'
        )
        problems = []
        hw = client.fetch_deadline_overview(courses=[A], refresh=True, issues=problems)
        self.assertEqual([r["title"] for r in hw], ["例题"])
        self.assertEqual(problems[0]["source"], "作业")
        response.text = '<tr class="dataTr"><td>不完整</td></tr>'
        self.assertTrue(read_exams(client)[1])

    def test_detail_failure_preserves_previous_time_only_in_cache(self):
        store = Store(self.path)
        entry = {"key": "10|1", "course": A["name"], "title": "习题", "url": ""}
        store.set_deadlines([dict(entry, deadline_dt=NOW)])
        fresh = [dict(entry, deadline_dt=None, detail_error=True)]
        store.set_deadlines(fresh, [issue("作业详情", A)])
        self.assertIsNone(fresh[0]["deadline_dt"])
        self.assertTrue(store.get_deadlines()[0]["stale"])
        self.assertEqual(store.get_deadlines()[0]["deadline_iso"], NOW.isoformat())
        store.set_deadlines([entry])
        self.assertFalse(store.get_deadlines()[0].get("stale"))
        self.assertIsNone(store.get_deadlines()[0]["deadline_iso"])

    def test_course_failure_does_not_hide_exam_rows(self):
        client = FakeClient()
        client.fetch_courses = Mock(side_effect=TimeoutError("do-not-include-in-report"))
        with patch(
            "xuexitong_mcp.tasks.task_board", wraps=lambda *a, **kw: task_board(*a, now=NOW, **kw)
        ):
            result = fetch_board(client)
        self.assertEqual(result["counts"]["考试"], 1)
        self.assertEqual(result["issues"], [issue("课程列表")])
        self.assertNotIn("do-not-include", str(result))

    def test_non_course_page_does_not_close_homework_module(self):
        store = Store(self.path)
        client = FakeClient()
        client.fetch_homework = ChaoxingClient.fetch_homework.__get__(client)
        watcher = Watcher(client, store)
        cid = watcher._cid(A)
        client.fetch_course_page = Mock(return_value="<html>请登录</html>")
        with self.assertRaises(RuntimeError) as error:
            watcher._scan_course(A, {})
        self.assertNotIsInstance(error.exception, HomeworkUnavailable)
        self.assertNotIn("作业签名", str(error.exception))
        self.assertTrue(store.course_state(cid)["homework_open"])
        client.fetch_course_page.return_value = '<input id="enc" value="demo">'
        with self.assertRaises(HomeworkUnavailable):
            client.fetch_homework(A)
        watcher._scan_course(A, {})
        self.assertFalse(store.course_state(cid)["homework_open"])
        client.fetch_course_page.return_value = '<input id="openc" value="demo"><input id="workEnc" value="demo">'
        client.get = Mock(return_value=Mock(text="暂无作业"))
        watcher._scan_course(A, {})
        self.assertTrue(store.course_state(cid)["homework_open"])

    def test_closed_courses_retry_and_recover_in_manual_and_regular_scans(self):
        for full in (None, False, True):
            with self.subTest(full=full):
                store = Store(self.path)
                client = FakeClient()
                watcher = Watcher(client, store)
                for c in (A, B):
                    cid = watcher._cid(c)
                    store.course_state(cid, c["name"])
                    store.set_homework_open(cid, False)
                # 手动刷新和巡检都复用本轮一次列表请求（包括旧关闭标记）。
                with patch("assistant.watcher.time.sleep"):
                    if full is None:
                        watcher.refresh_progress()
                        watcher.refresh_tasks()
                    else:
                        watcher.scan_once(full=full)
                self.assertEqual(client.calls, [("1", True), ("2", True)])
                self.assertTrue(task_view(store, NOW)["complete"])
                store.save()
                restored = Store(self.path)
                for c in (A, B):
                    self.assertTrue(restored.course_state(watcher._cid(c))["homework_open"])

    def test_recovered_course_resumes_homework_diff(self):
        store = Store(self.path)
        client = FakeClient()
        watcher = Watcher(client, store)
        cid = watcher._cid(A)
        store.course_state(cid, A["name"])
        store.diff_homework(cid, ["题二"])
        store.clear_fresh(cid)
        store.set_homework_open(cid, False)
        events = watcher._scan_course(A, {})
        self.assertTrue(store.course_state(cid)["homework_open"])
        self.assertEqual([event["title"] for event in events if event["kind"] == "homework"], ["题一"])
        self.assertEqual(client.calls, [("1", True)])

    def test_scan_once_reuses_failed_and_successful_lists(self):
        store = Store(self.path)
        client = FakeClient()
        watcher = Watcher(client, store)
        with patch("assistant.watcher.time.sleep"):
            watcher.scan_once(full=True)
            self.assertEqual(client.calls, [("1", False), ("2", False)])
            self.assertTrue(task_view(store, NOW)["complete"])
            client.calls.clear()
            client.fail = True
            with patch.object(client, "fetch_schedule_full", side_effect=TimeoutError()):
                watcher.scan_once()
            self.assertEqual(client.calls, [("1", False), ("2", False)])
            self.assertIn("已用上次课表", task_view(store, NOW)["warning"])
            client.fail = False
            watcher.refresh_tasks()
            self.assertTrue(task_view(store, NOW)["complete"])

    @unittest.skipUnless(sys.platform == "win32", "Windows 桌面")
    def test_worker_pauses_queued_scans_and_extras(self):
        from assistant.app import ScanWorker
        store = Store(self.path)
        client = FakeClient()
        worker = ScanWorker(client, store, Mock(), {})
        client.fetch_homework = Mock(side_effect=AntispiderError())
        client.fetch_exams = Mock()
        worker.do_scan()
        worker.trigger.emit(False)
        worker.startup_trigger.emit(True)
        worker.extras_request.emit("exams")
        client.fetch_homework.assert_called_once()
        client.fetch_exams.assert_not_called()
        self.assertTrue(Store(self.path).antispider_paused)

    @unittest.skipUnless(sys.platform == "win32", "Windows 桌面")
    def test_scan_worker_refresh_signals_without_network(self):
        from assistant.app import ScanWorker

        store = Store(self.path)
        client = FakeClient()
        worker = ScanWorker(client, store, Mock(), {"email_enabled": False})
        ready, scanning = [], []
        worker.hw_ready.connect(lambda: ready.append(True))
        worker.scan_state.connect(scanning.append)
        with patch("assistant.watcher.time.sleep"):
            worker.do_scan(True)
            self.assertEqual(scanning, [True, False])
            self.assertTrue(task_view(Store(self.path), NOW)["complete"])
            client.fail = True
            worker.hw_request.emit()
            self.assertFalse(task_view(Store(self.path), NOW)["complete"])
            client.fail = False
            worker.hw_request.emit()
            self.assertEqual(ready, [True, True])
            self.assertTrue(task_view(Store(self.path), NOW)["complete"])

    def test_cli_and_mcp_partial(self):
        from xuexitong_mcp import server

        client = FakeClient()
        self.assertIsNone(cli.build_parser().parse_args(["hw"]).course)
        client.fail = True
        out = io.StringIO()
        with patch.object(cli, "_client", return_value=client), contextlib.redirect_stdout(out):
            args = cli.build_parser().parse_args(["tasks", "--json", "--all-courses"])
            self.assertEqual(cli.cmd_tasks(args), 4)
        report = json.loads(out.getvalue())
        self.assertFalse(report["complete"])
        self.assertIn("班级 2", report["warning"])
        with patch.object(server, "_client", return_value=client):
            self.assertIn("读取不完整", server.get_task_overview())
            self.assertIn("读取不完整", server.get_homework_deadlines())


if __name__ == "__main__":
    unittest.main()
