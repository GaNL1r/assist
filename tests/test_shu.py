"""上海大学课表使用虚构数据，离线验证课表解析和来源隔离。"""

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from assistant.shu import (
    MAX_BYTES,
    ScheduleError,
    make_schedule,
    parse_schedule,
    parse_weeks,
)
from assistant.snapshot import active_course_names, build_snapshot, week_grid
from assistant.store import Store
from xuexitong_mcp.client import build_ics, ms_to_date

MONDAY = "2026-09-14"
TODAY = datetime(2026, 9, 14, 8, 30)
ROW = {"kcmc": "课表示例", "weekday_num": 1, "period_simple": "1-2", "weeks": "1-16周(单)",
       "room": "A101", "teacher": "测试教师", "jxb_id": "ignore-me", "student": "discard-me"}


def encode(**data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8-sig")


def schedule(first=MONDAY, weeks=16):
    lessons = parse_schedule(encode(success=True, courses=[ROW], count=1))
    return make_schedule(lessons, first, weeks)


class ScheduleParserTests(unittest.TestCase):
    def test_csv_template_and_bad_rows(self):
        path = Path(__file__).resolve().parents[1] / "docs" / "shu-schedule.example.csv"
        lessons = parse_schedule(path.read_bytes(), from_csv=True)
        self.assertEqual(len(lessons), 3)
        self.assertEqual(lessons[2]["weeks"], "1,5,9,13")
        self.assertEqual((lessons[1]["beginNumber"], lessons[1]["dayOfWeek"]), (5, 3))
        for text in ["姓名,学号", "课程名称,星期,节次,周次\n示例,一,1-2,1,2,3周", "课程名称,星期,节次,周次"]:
            with self.assertRaises(ScheduleError):
                parse_schedule(text.encode(), from_csv=True)

    def test_weeks_and_fractional_terms(self):
        for text, expected in (("1-8周", set(range(1, 9))), ("9-16周", set(range(9, 17))),
                               ("1,5,9,13周", {1, 5, 9, 13}), ("2-16周(双)", set(range(2, 17, 2))),
                               ("第 9–15 周（单）", {9, 11, 13, 15}), ("1-3,6-8周(双)", {2, 6, 8}),
                               ("1-5周(单)，6-8周(双)、10周", {1, 3, 5, 6, 8, 10})):
            with self.subTest(text=text):
                self.assertEqual(parse_weeks(text), expected)
        for text in ("", None, "3-1周", "0-15周", "1-16周,abc", "1-999999999", "3周(双)"):
            with self.assertRaises(ScheduleError):
                parse_weeks(text)

    def test_kblist_fields_single_section_and_duplicates(self):
        item = {"kcmc": "单节", "jc": "第12节", "xqjmc": "星期日", "zcd": "1周", "xm": "老师",
                "cdmc": "B101", "student": "ignore-me"}
        lessons = parse_schedule(encode(kbList=[item, item, dict(item, jcs="12", xqj=7, zcd="3,4周")]))
        self.assertEqual(lessons, [{"name": "单节", "weeks": "1,3-4", "dayOfWeek": 7,
                                    "length": 1, "beginNumber": 12, "teacherName": "老师", "location": "B101"}])

    def test_empty_failed_malformed_incomplete_have_safe_errors(self):
        for raw in [b"", b"\xff", b"<html>login</html>", b"[]", b"x" * (MAX_BYTES + 1),
                    encode(courses=[]), encode(kbList=[]), encode(courses=[ROW], count=2),
                    encode(success=False, courses=[ROW], message="private-data"),
                    *(encode(courses=[ROW, dict(ROW, **change)]) for change in [
                        {"period_simple": "3-1"}, {"period_simple": "13"}, {"weekday_num": 8},
                        {"weeks": "private-data"}, {"kcmc": ""}])]:
            with self.assertRaises(ScheduleError) as cm:
                parse_schedule(raw)
            self.assertNotIn("private-data", str(cm.exception))
            self.assertNotIn(ROW["kcmc"], str(cm.exception))

    def test_authorized_empty_kblist_keeps_offline_import_strict(self):
        self.assertEqual(parse_schedule(encode(kbList=[]), allow_empty_kb=True), [])
        for raw in (encode(courses=[]), encode(success=False, kbList=[]), encode(kbList=None), encode()):
            with self.assertRaises(ScheduleError):
                parse_schedule(raw, allow_empty_kb=True)

    def test_require_explicit_monday_and_enough_weeks(self):
        for first in ("", "2026-09-15", "2026-02-30", "2026-W02", "20260914"):
            with self.assertRaises(ScheduleError):
                schedule(first)
        with self.assertRaises(ScheduleError):
            schedule(weeks=8)

    def test_calendar_time_and_stable_distinct_uid(self):
        rows = [dict(ROW, weekday_num=day, weeks="1周") for day in [1, 2]]
        sched = make_schedule(parse_schedule(encode(courses=rows)), MONDAY, 16)
        self.assertEqual(ms_to_date(sched["curriculum"]["firstWeekDate"]), TODAY.date())
        text = build_ics(sched["lessons"], sched["curriculum"])
        self.assertIn("DTSTART:20260914T080000", text)
        self.assertIn("DTEND:20260914T094000", text)
        self.assertEqual(len({s for s in text.splitlines() if s.startswith("UID:")}), 2)
        self.assertEqual(schedule()["lessons"][0]["lessonId"], sched["lessons"][0]["lessonId"])


class OfflineScheduleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "store.json"
        self.store = Store(str(self.path))
        self.learning = {"lessons": [{"name": "学习通课程", "courseId": 11, "classId": 12}]}
        self.store.set_schedule(self.learning)
        self.store.update_shu_term(MONDAY, schedule())

    def test_private_cache_reload_and_isolation(self):
        if sys.platform == "win32":
            self.assertTrue(json.loads(self.path.read_bytes())["protected"])
            self.assertNotIn(ROW["kcmc"].encode(), self.path.read_bytes())
        store = Store(str(self.path))
        cached = store.get_display_schedule(TODAY.date())
        self.assertNotRegex(json.dumps(cached), "ignore-me|discard-me|courseId|classId")
        self.assertEqual(active_course_names(store), {"学习通课程"})
        self.assertEqual(store.get_schedule()["lessons"], self.learning["lessons"])
        with patch("assistant.shu_auth.ShuSession.request", side_effect=AssertionError("不应访问网络")):
            snap = build_snapshot(None, store, TODAY)
            self.assertEqual(snap["current"]["name"], ROW["kcmc"])
            grid = week_grid(store, now=TODAY)
            self.assertEqual((grid["week"], len(grid["nodeLabels"])), (1, 12))
            self.assertEqual(grid["blocks"][0]["name"], ROW["kcmc"])
            self.assertEqual(week_grid(store, offset=1, now=TODAY)["blocks"], [])
        client = Mock()
        client.fetch_schedule_full.return_value = self.learning
        self.assertEqual(build_snapshot(client, store, TODAY, refresh=True)["current"], snap["current"])
        client.fetch_schedule_full.side_effect = TimeoutError
        self.assertEqual(build_snapshot(client, store, TODAY, refresh=True)["current"], snap["current"])

    def test_separate_terms_overlap_and_fallback(self):
        spring = "2027-03-01"
        self.store.update_shu_term(spring, schedule(spring))
        self.assertEqual(self.store.get_display_schedule(TODAY.date())["first"], MONDAY)
        self.assertEqual(self.store.get_display_schedule(date(2027, 3, 7))["first"], spring)
        self.assertEqual(self.store.get_display_schedule(date(2027, 2, 28)), self.store.get_schedule())
        with self.assertRaises(ScheduleError):
            self.store.update_shu_term("2026-09-21", schedule("2026-09-21"))
        self.assertEqual(len(self.store.shu_terms()), 2)
        self.store.update_shu_term(MONDAY, None)
        self.assertEqual(self.store.get_display_schedule(TODAY.date()), self.store.get_schedule())
        self.assertEqual(len(Store(str(self.path)).shu_terms()), 1)

    def test_failed_save_preserves_cache(self):
        before = self.path.read_bytes()
        cached = self.store.get_display_schedule(TODAY.date())
        with self.assertRaises(ScheduleError):
            self.store.update_shu_term(MONDAY, {"first": MONDAY, "lessons": []})
        with patch("assistant.store.write_private", side_effect=OSError):
            with self.assertRaises(OSError):
                self.store.update_shu_term(MONDAY, schedule(weeks=20))
            with self.assertRaises(OSError):
                self.store.update_shu_term(MONDAY, None)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.get_display_schedule(TODAY.date()), cached)
