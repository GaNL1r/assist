"""待办汇总。网络层只返回结构化问题，任何原始异常、登录信息和链接都不进公开报告。"""

from __future__ import annotations

from datetime import datetime, timedelta
from time import sleep

# 网络、HTTP、页面结构和字段解析错误只影响当前来源。requests 的网络异常继承 OSError。
READ_ERRORS = (
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    OverflowError,
)


class AntispiderError(RuntimeError):
    """学习通要求本人看图验证，不能当作单个来源失败继续请求。"""

    def __init__(self):
        super().__init__("学习通触发 9010 验证，请完成人工验证后再试。")


ANTISPIDER_HINT = "学习通触发 9010 验证，已暂停自动巡检。请到「设置 → 学习通账号」看图验证后再刷新。"


def wait_between_requests(seconds: float, stop_check=None) -> None:
    """只在下一次请求前等待；退出时最多等一个 100ms 小段。"""
    if stop_check is None:
        sleep(seconds)
        return
    remaining = round(seconds * 1000)
    while remaining > 0:
        if stop_check():
            raise InterruptedError
        step = min(100, remaining)
        sleep(step / 1000)
        remaining -= step
    if stop_check():
        raise InterruptedError


def course_key(course: dict) -> str:
    """课程和班级共同标识一次选课。"""
    return f"{course['courseid']}|{course['clazzid']}"


def issue(source: str, course: dict | None = None, reason: str = "读取失败") -> dict:
    return {
        "source": source,
        "course": course.get("name", "") if course else "",
        "key": course_key(course) if course else "",
        "reason": reason,
    }


def warning(issues: list[dict]) -> str:
    """合并同一班级同一来源的问题，避免相同错误刷屏。"""
    if not issues:
        return ""
    if any(item["source"] == "9010" for item in issues):
        return ANTISPIDER_HINT
    labels = []
    for item in issues:
        label = item["course"]
        if label and item["key"]:
            label += f"（班级 {item['key'].split('|')[-1]}）"
        labels.append(f"{label}{item['source']}{item['reason']}")
    return "读取不完整，可能有遗漏。" + "、".join(dict.fromkeys(labels)) + "。请刷新重试。"


def read_courses(client, *, refresh=False) -> tuple[list[dict], list[dict]]:
    """保留有效选课，区分请求失败、空列表和部分课程异常。"""
    try:
        raw = client.fetch_courses(refresh=True) if refresh else client.fetch_courses()
        valid = [
            c
            for c in raw
            if isinstance(c, dict)
            and c.get("courseid")
            and c.get("clazzid")
            and isinstance(c.get("name"), str)
            and c["name"].strip()
        ]
    except AntispiderError:
        raise
    except READ_ERRORS:
        return [], [issue("课程列表")]
    if not raw:
        return [], [issue("课程列表", reason="为空")]
    partial = len(raw) != len(valid) or getattr(client, "course_list_partial", False)
    issues = [issue("课程列表", reason="部分课程无法识别")] if partial else []
    return selected_courses(valid), issues


def read_progress(client, course: dict) -> dict:
    """统一桌面和命令行的任务点解析，不能把失败当成已完成。"""
    row = {
        "course": course["name"],
        "key": course_key(course),
        "done": None,
        "total": None,
        "error": None,
    }
    try:
        progress = client.fetch_chapters(course, with_nodes=False)["progress"]
        if not progress:
            row["error"] = "无进度数据"
        else:
            done, total = progress
            if not isinstance(done, int) or not isinstance(total, int) or not 0 <= done <= total:
                raise ValueError
            row.update(done=done, total=total)
    except AntispiderError:
        raise
    except READ_ERRORS:
        row["error"] = "任务点读取失败"
    return row


def read_exams(client) -> tuple[list[dict], list[dict]]:
    """区分已确认的空考试表与格式变化、网络失败。"""
    from .client import parse_exam_rows

    try:
        raw = client.fetch_exams()
        rows = parse_exam_rows(raw)
        if len(rows) != len(raw):
            return rows, [issue("考试", reason="部分行无法识别")]
        return rows, []
    except AntispiderError:
        raise
    except READ_ERRORS:
        return [], [issue("考试")]


def _date(value) -> datetime | None:
    try:
        value = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return value.astimezone().replace(tzinfo=None) if value.tzinfo is not None else value
    except (ValueError, TypeError, OverflowError):
        return None


def task_board(
    homework: list[dict],
    exams: list[dict],
    progress: list[dict],
    issues: list[dict],
    now: datetime | None = None,
    *,
    links=False,
    activities=(),
    custom_todos=None,
) -> dict:
    """按截止或开考时间排待办，截止未知及逾期项目保留在末尾。"""
    now = now or datetime.now()
    items = []
    seen = set()
    problems = list(issues)
    counts = {"作业": 0, "考试": 0, "任务点": 0, "活动": 0}
    if custom_todos is not None:
        counts["待办"] = 0
    points = 0

    def add(kind, row, title, due, status, identity):
        if (kind, identity) in seen:
            return False
        seen.add((kind, identity))
        counts[kind] += 1
        entry = {
            "kind": kind,
            "course": row.get("course", ""),
            "title": title,
            "key": row.get("key", ""),
            "status": status,
            "time": due.isoformat() if due else None,
            "urgent": due is not None and now <= due <= now + timedelta(hours=24),
            "expired": due is not None and due < now,
            "stale": bool(row.get("stale")),
        }
        if kind == "活动":
            entry["source"] = row["source"]
        if kind == "待办":
            entry.update(source="手动", todoId=row["id"])
        if links and kind == "作业":
            entry.update(url=row.get("url", ""), courseUrl=row.get("courseUrl", ""))
        items.append(entry)
        return True

    for row in custom_todos or ():
        if not row["done"]:
            add("待办", row, row["title"], _date(row["deadline"]), "", row["id"])
    for row in homework:
        if row.get("done"):
            continue
        due = _date(row.get("deadline_dt") or row.get("deadline_iso"))
        add(
            "作业",
            row,
            row["title"],
            due,
            row.get("status", ""),
            (row.get("key") or row["course"], row.get("url") or row["title"]),
        )
    for row in exams:
        start = _date(row.get("start"))
        end = _date(row.get("end")) or start
        if not start or end < now or row.get("answer") in ("已交", "已提交", "已完成", "已交卷"):
            continue
        ongoing = start <= now
        add(
            "考试",
            row,
            row["name"],
            end if ongoing else start,
            "进行中" if ongoing else "待开考",
            (row["name"], start, end),
        )
    for row in activities:
        due = _date(row.get("deadline_iso"))
        if due and due < now:
            continue
        add("活动", row, row["title"], due, row["status"], (row["key"], row["source"], row["id"]))
    for row in progress:
        if row.get("error"):
            problems.append(
                {
                    "source": "任务点",
                    "course": row["course"],
                    "key": row.get("key", ""),
                    "reason": "未能确认进度",
                }
            )
        done, total = row.get("done"), row.get("total")
        if done is None or total is None or done >= total:
            continue
        if add(
            "任务点",
            row,
            f"还剩 {total - done} 个任务点",
            None,
            f"已完成 {done}/{total}",
            row.get("key") or row["course"],
        ):
            points += total - done
    items.sort(
        key=lambda r: (r["expired"], not r["time"], r["time"] or "", r["course"], r["title"])
    )
    return {
        "complete": not problems,
        "issues": problems,
        "warning": warning(problems),
        "total": len(items),
        "counts": counts,
        "points_left": points,
        "urgent": sum(r["urgent"] for r in items),
        "items": items,
    }


def fetch_board(client, only_courses=None, *, refresh=False, issues=None, lessons=()) -> dict:
    """命令行与 MCP 共用，任一来源失败都保留其余来源。"""
    from .activities import read_activities

    problems = list(issues or [])
    courses, errors = read_courses(client, refresh=refresh)
    problems.extend(errors)
    courses = selected_courses(courses, only_courses, lessons=lessons)
    try:
        hw = client.fetch_deadline_overview(
            courses=courses, issues=problems, refresh=refresh, horizon_days=None
        )
    except AntispiderError:
        raise
    except READ_ERRORS:
        hw = []
        problems.append(issue("作业"))
    exams, errors = read_exams(client)
    problems.extend(errors)
    activities, errors = read_activities(client, courses)
    problems.extend(errors)
    try:
        progress = client.fetch_progress_overview(courses=courses)
    except AntispiderError:
        raise
    except READ_ERRORS:
        progress = []
        problems.append(issue("任务点"))
    return task_board(hw, exams, progress, problems, activities=activities)


def selected_courses(courses, names=None, *, lessons=()) -> list[dict]:
    """按课表中的班级匹配，同名往年课不混入。缺少课程编号时才回退到课名。"""
    pairs, ids, identified = set(), set(), set()
    fallback = set(names or ())
    for lesson in lessons:
        cid = str(lesson.get("courseId") or lesson.get("courseid") or "").strip()
        clazz = str(lesson.get("classId") or lesson.get("clazzid") or "").strip()
        name = str(lesson.get("name") or "").strip()
        if cid in ("", "0", "-1"):
            if name:
                fallback.add(name)
            continue
        identified.add(name)
        if clazz in ("", "0", "-1"):
            ids.add(cid)
        else:
            pairs.add(f"{cid}|{clazz}")
    # 同门课可能只有部分课次附带编号，不能再用无编号的课次扩大范围。
    fallback -= identified
    unique = {course_key(c): c for c in courses}
    if not (pairs or ids or fallback):
        return list(unique.values())
    return [c for key, c in unique.items() if key in pairs or str(c["courseid"]) in ids
            or any(n in c["name"] or c["name"] in n for n in fallback)]


def format_board(board: dict, urgent_only=False) -> str:
    """CLI 和 MCP 输出相同的范围提示、紧急数量和任务列表。"""
    lines = [board["warning"]] if board["warning"] else []
    counts = board["counts"]
    lines.append(
        f"已读到 {board['total']} 项 · 作业 {counts['作业']} · 考试 {counts['考试']} · "
        f"课程活动 {counts['活动']} · 任务点 {board['points_left']} 个（{counts['任务点']} 门课） · 24 小时内 {board['urgent']} 项"
    )
    for r in board["items"]:
        if urgent_only and not r["urgent"]:
            continue
        when = (r["time"] or "时间未知")[:16].replace("T", " ")
        mark = "已过期 " if r["expired"] else "紧急 " if r["urgent"] else ""
        lines.append(
            f"{mark}{when} | {r.get('source', r['kind'])} | {r['course']} {r['title']} | {r['status']}"
        )
    return "\n".join(lines)
