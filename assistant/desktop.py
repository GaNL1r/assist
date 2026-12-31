"""桌面视图仅消费现有快照。输出可序列化，不带账号、班级 ID、链接或原始错误。"""

from datetime import datetime, timedelta

from assistant.snapshot import week_lessons, week_of
from xuexitong_mcp.widget import lesson_rows, pick_current_next


def _course(snap: dict, schedule: dict, now: datetime) -> dict:
    if not snap.get("has_schedule") and not schedule.get("lessons"):
        return {"label": "课程表", "name": "课表尚未同步", "detail": "等待下一次巡检"}
    current, following = pick_current_next(snap.get("rows", []), now)
    row = current or following
    day = "今天"
    if not row:
        # 跨周时按明天的教学周筛选，不能沿用本周的课。
        tomorrow = now.date() + timedelta(days=1)
        week = week_of(schedule, tomorrow)
        try:
            rows = lesson_rows(week_lessons(schedule, week), schedule.get("curriculum", {}),
                               week, tomorrow)
        except (ValueError, TypeError, IndexError, OverflowError):
            rows = []
        row = rows[0] if rows else None
        day = "明天"
    if not row:
        return {"label": "今日课程", "name": "今天的课已结束" if snap.get("rows") else "今天没有课",
                "detail": snap.get("week_label") or "暂无后续安排"}
    return {"label": "正在上课" if current else "下一节课", "name": row["name"],
            "detail": f"{day} {row['start']:%H:%M}–{row['end']:%H:%M}  ·  {row.get('location') or '地点待定'}"}


def desktop_view(snap: dict, board: dict, schedule: dict, *, private: bool = False,
                 now: datetime | None = None) -> dict:
    """只投影界面需要的字段。隐私模式下连隐藏的列表模型也不提供明细。"""
    now = now or datetime.now()
    issues = board.get("issues", [])
    pending = issues and all(i.get("reason") == "尚未同步" for i in issues)
    result = {
        "clock": now.strftime("%H:%M"), "date": snap.get("date_label", ""),
        "lastSync": snap.get("last_sync", "—"), "total": board["total"],
        "urgent": board["urgent"], "complete": board["complete"],
        "warning": "" if board["complete"] else ("待办尚未同步" if pending else "读取不完整，可能有遗漏"),
        "lesson": {}, "items": [],
    }
    if any(problem.get("source") == "9010" for problem in issues):
        result["warning"] = "9010 · 请到设置验证"
    if not private:
        result["lesson"] = _course(snap, schedule, now)
        fields = ("title", "course", "kind", "source", "status", "deadlineLabel", "remainText",
                  "urgent", "urgency", "stale")
        for row in board["items"]:
            item = {key: row[key] for key in fields}
            if row.get("todoId"):
                item["todoId"] = row["todoId"]
            result["items"].append(item)
    return result
