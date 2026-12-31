"""将课堂活动、课程任务包转成待办。两种来源独立读取，单条异常不丢掉整门课。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .tasks import AntispiderError, READ_ERRORS, course_key, issue, wait_between_requests

SOURCES = ("课堂活动", "任务包")
_CN = timezone(timedelta(hours=8))


def _entries(payload) -> list:
    """识别直接数组和两种接口的常见列表包装。"""
    if isinstance(payload, list):
        return payload
    if (
        isinstance(payload, dict)
        and payload.get("success") is not False
        and payload.get("result") is not False
    ):
        for obj in (payload.get("data"), payload):
            if isinstance(obj, list):
                return obj
            if isinstance(obj, dict):
                for field in (
                    "activeList",
                    "taskList",
                    "taskListList",
                    "tasks",
                    "list",
                    "records",
                    "data",
                ):
                    if isinstance(obj.get(field), list):
                        return obj[field]
    raise ValueError("未能识别活动列表")


def _deadline(value) -> str | None:
    if value in (None, "", 0, "0", -1, "-1"):
        return None
    if str(value).isdigit():
        stamp = int(value)
        dt = datetime.fromtimestamp(stamp / 1000 if stamp > 10**11 else stamp, _CN)
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo:
            dt = dt.astimezone(_CN)
    return dt.replace(tzinfo=None).isoformat(timespec="seconds")


def _ongoing(item: dict, source: str) -> str | None:
    """只收进行中的活动和未完成的任务包，完成条件以平台进度为准。"""
    if source == "课堂活动":
        status = str(item["status"])
        if status not in ("0", "1", "2"):
            raise ValueError("未能识别活动状态")
        return "进行中" if status == "1" else None
    total = int(item.get("planCount") or 0)
    done = int(item.get("planFinishCount") or 0)
    if (
        item.get("userTaskQualifyStatus") in ("已达标", "已完成")
        or float(item.get("taskStudyProgress") or 0) >= 1
        or total > 0
        and done >= total
    ):
        return None
    return f"进度 {done}/{total}" if total else "待完成"


def read_activities(client, courses, stop_check=None) -> tuple[list[dict], list[dict]]:
    """每门课程只各查一次列表；失败按班级及来源汇总，可精确保留旧缓存。"""
    items, problems = [], []
    for index, course in enumerate(courses):
        if index:
            wait_between_requests(0.4, stop_check)
        for source in SOURCES:
            if stop_check and stop_check():
                raise InterruptedError
            try:
                entries = _entries(client.fetch_activity_list(course, source))
            except AntispiderError:
                raise
            except READ_ERRORS:
                problems.append(issue(source, course))
                continue
            partial = False
            for raw in entries:
                if not isinstance(raw, dict):
                    partial = True
                    continue
                try:
                    status = _ongoing(raw, source)
                    if not status:
                        continue
                    title = (
                        raw.get("nameOne") or raw.get("name") or raw.get("title") or ""
                    ).strip()
                    if not title:
                        raise ValueError
                except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
                    partial = True
                    continue
                try:
                    due = _deadline(raw.get("endTime") or raw.get("endDate"))
                except (TypeError, ValueError, OverflowError, OSError):
                    due = None
                    partial = True
                items.append(
                    {
                        "key": course_key(course),
                        "course": course["name"],
                        "source": source,
                        "title": title,
                        "status": status,
                        "id": str(raw.get("id") or raw.get("activeId") or title),
                        "deadline_iso": due,
                    }
                )
            if partial:
                problems.append(issue(source, course, "部分条目无法识别"))
    return items, problems
