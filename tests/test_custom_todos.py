"""手动待办和批量隐藏的离线回归。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from assistant.desktop import desktop_view
from assistant.reminders import ReminderEngine
from assistant.snapshot import active_course_names, task_view
from assistant.store import Store

NOW = datetime(2026, 12, 16, 16)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "store.json")


def homework(title, deadline=None, **fields):
    return {"course": "示例课", "title": title, "deadline_dt": deadline, **fields}


def test_todo_crud_encryption_and_plain_text(store):
    title = '<a href="http://example.invalid">记录</a>'
    todo_id = store.add_custom_todo(title, "  ", "2026-12-20")
    untouched = store.add_custom_todo(title)
    assert todo_id != untouched
    row = store.custom_todos()[0]
    assert row == {"id": todo_id, "title": title, "course": "个人", "deadline": "2026-12-20T23:59",
                   "done": False, "created_at": row["created_at"]}
    assert datetime.fromisoformat(row["created_at"])
    row["title"] = "破坏副本"
    assert store.custom_todos()[0]["title"] == title
    assert store.set_custom_todo_done(todo_id, True)
    restored = Store(store.path)
    assert restored.custom_todos()[0]["done"] is True
    assert restored.set_custom_todo_done(todo_id, False)
    assert restored.delete_custom_todo(todo_id)
    assert not restored.delete_custom_todo(todo_id)
    assert not restored.set_custom_todo_done(todo_id, True)
    assert [r["id"] for r in Store(store.path).custom_todos()] == [untouched]
    from xuexitong_mcp.storage import WINDOWS
    if WINDOWS:
        contents = Path(store.path).read_bytes()
        assert b'"protected": true' in contents
        assert b'example.invalid' not in contents


@pytest.mark.parametrize(("source", "expected"), [("", ""), ("2026-12-20", "2026-12-20T23:59"),
    ("2026-12-20 08:01", "2026-12-20T08:01"), ("2024-02-29T00:00", "2024-02-29T00:00")])
def test_valid_deadline(store, source, expected):
    store.add_custom_todo("示例", deadline=source)
    assert store.custom_todos()[0]["deadline"] == expected


@pytest.mark.parametrize("value", ["明天", "2026-02-29", "2026-13-20", "2026-12-20 24:00",
                                    "2026-12-20T04:00+08:00", "2026-12-20 09:05 extra"])
def test_invalid_deadline_no_write(store, value):
    with pytest.raises(ValueError, match="截止时间请填"):
        store.add_custom_todo("示例", deadline=value)
    assert store.custom_todos() == [] and not Path(store.path).exists()


@pytest.mark.parametrize(("title", "course"), [("   ", ""), ("条目\n下一行", ""), ("x" * 121, ""),
                                                 ("示例", "有\t控制符"), ("示例", "x" * 41)])
def test_invalid_title_or_course(store, title, course):
    with pytest.raises(ValueError, match="请写成一行"):
        store.add_custom_todo(title, course)


def test_concurrent_inserts_and_write_failure(store):
    with ThreadPoolExecutor(6) as pool:
        ids = list(pool.map(store.add_custom_todo, map(str, range(16))))
    assert set(ids) == {row["id"] for row in Store(store.path).custom_todos()}
    before = store.custom_todos()
    with patch("assistant.store.write_private", side_effect=OSError):
        with pytest.raises(OSError):
            store.set_custom_todo_done(ids[0], True)
        with pytest.raises(OSError):
            store.delete_custom_todo(ids[0])
    assert store.custom_todos() == before


def test_view_order_and_sync_isolation(store):
    urgent = store.add_custom_todo("提前准备", "自定义课程", "2026-12-16 17:00")
    someday = store.add_custom_todo("不限时间")
    duplicate = store.add_custom_todo("提前准备", "自定义课程", "2026-12-16 17:00")
    completed = store.add_custom_todo("已经做完")
    store.set_custom_todo_done(completed, True)
    store.set_schedule({"lessons": [{"name": "同步课程"}]})
    store.set_deadlines([homework("旧作业", NOW - timedelta(days=1)), homework("稍后交", NOW + timedelta(hours=2))])
    store.set_shu_exams(("2026", "3"), [{"name": "教务考试", "start": "2026-12-17T17:00:00"}])
    store.save()
    board = task_view(Store(store.path), NOW)
    assert {r["todoId"] for r in board["items"][:2]} == {urgent, duplicate}
    assert [r["title"] for r in board["items"][2:]] == ["稍后交", "教务考试", "不限时间", "旧作业"]
    assert board["items"][-2]["todoId"] == someday
    assert board["items"][-2]["deadlineLabel"] == "无截止时间"
    assert board["completedTodos"] == [{"id": completed, "title": "已经做完"}]
    assert board["counts"]["待办"] == 3 and board["urgent"] == 3
    assert board["expiredHomework"] == 1
    assert "自定义课程" not in active_course_names(store)
    assert not store.get_exams()
    assert desktop_view({}, board, {}, now=NOW)["items"][0]["source"] == "手动"
    assert desktop_view({}, board, {}, private=True, now=NOW)["items"] == []


def test_custom_reminders_follow_milestones_and_drop_pending_when_done_or_deleted(store):
    first = store.add_custom_todo("同名", "示例课", "2026-12-17 20:00")
    second = store.add_custom_todo("同名", "示例课", "2026-12-17 20:00")
    store.add_custom_todo("无截止")
    store.add_custom_todo("过期手动", deadline="2026-12-15 20:00")
    engine = ReminderEngine(store, {"dnd": "10:00-17:00"})
    first_events = engine.check_custom([], NOW)
    assert {e["todoId"] for e in first_events} == {first, second}
    assert all(e["reason"] == "D-3" and e["silent"] for e in first_events)
    for event in first_events:
        store.push_pending(event)
    assert not store.pop_pending(NOW, include_custom=False)
    assert not engine.check_custom([], NOW)
    assert store.set_custom_todo_done(first, True)
    assert store.delete_custom_todo(second)
    assert not store.pop_pending(NOW + timedelta(hours=1))
    later = NOW + timedelta(hours=5)
    assert not engine.check_custom([], later)
    assert store.set_custom_todo_done(first, False)
    assert [e["reason"] for e in engine.check_custom([], later)] == ["D-1"]
    assert set(store.reminder_state()) == {f"todo:{first}"}


def test_batch_hide_only_expired_homework_is_persistent_and_reversible(store):
    same = store.add_custom_todo("同名", "示例课", "2026-12-15")
    overdue = NOW - timedelta(minutes=1)
    store.set_deadlines([homework("同名", overdue, url="first"), homework("同名", NOW, url="second"),
                         homework("已隐藏", overdue, url="already"), homework("已交", overdue, done=True),
                         homework("截止未知"), homework("未过期", NOW + timedelta(minutes=1)),
                         *(homework(f"作业 {i}", overdue) for i in range(210))])
    store.ignore_hw("示例课", "已隐藏")
    assert store.ignore_expired_hw(NOW) == 211
    assert store.ignore_expired_hw(NOW) == 0
    restored = Store(store.path)
    board = task_view(restored, NOW)
    assert [r["title"] for r in board["items"]] == ["同名", "未过期", "截止未知", "同名"]
    assert board["items"][-1]["todoId"] == same and board["expiredHomework"] == 0
    assert restored.unignore_hw_all() == 212
    assert task_view(Store(store.path), NOW)["expiredHomework"] == 212
