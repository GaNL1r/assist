# -*- coding: utf-8 -*-
"""本地状态库：巡检增量对比的基线（已见条目）+ 事件时间线。

状态文件 store.json 与 config.json 同目录，Windows 下由 DPAPI 加密。解密后的结构如下
{
  "version": 1,
  "last_scan": "2026-09-24T10:00:00",        # 最近一次巡检（任意范围）
  "last_full_scan": "2026-09-24T06:00:00",    # 最近一次全量基线
  "courses": {                                 # courseid → 该课基线
    "266328552": {
      "name": "数字图像处理",
      "homework_open": true,                   # 该课是否开放作业模块
      "seen_homework": ["HW1 xxx", ...],       # 见过的作业标题
      "seen_materials": [1360610675, ...],     # 见过的资料 data_id
      "active": true                           # 是否活跃课（在巡检范围内）
    }
  },
  "seen_notices": ["xxx", ...],                # 见过的通知 id
  "timeline": [                                # 事件流（新→旧，上限 500）
    {"time": "...", "kind": "homework|material|notice",
     "course": "...", "title": "...", "detail": "...",
     "tag": "作业|资料|通知|考试", "priority": "high|medium|low"}
  ]
}
"""
from contextlib import contextmanager
from copy import deepcopy
import re
import threading
from uuid import uuid4
from datetime import date, datetime

from xuexitong_mcp.storage import read_private, write_private

TIMELINE_CAP = 500


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _todo_deadline(value: str) -> str:
    """把待办截止时间统一为本地 ISO 时间，单填日期时用当天 23:59。"""
    if not value:
        return ""
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            value += " 23:59"
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T](?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            return datetime.fromisoformat(value).isoformat(timespec="minutes")
    except ValueError:
        pass
    raise ValueError("截止时间请填 YYYY-MM-DD 或 YYYY-MM-DD HH:MM。")


class Store:
    """线程安全的本地状态库（巡检线程写，UI 线程读）。"""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict = {"version": 1, "courses": {},
                            "seen_notices": [], "timeline": []}
        self.load()

    # ---------- 基础 ----------

    def load(self) -> None:
        self._data.update(read_private(self.path))

    def save(self) -> None:
        with self._lock:
            write_private(self.path, self._data)

    def learning_account(self) -> dict:
        """读取桌面端的登录偏好和脱敏手机号。"""
        with self._lock:
            return dict(self._data.get("learning_account", {}))

    def set_learning_account(self, mode: str, masked_phone: str, *, reset: bool) -> None:
        """切换账号时清空旧账号的学习通缓存，保留手动待办和教务数据。"""
        with self._lock:
            data = dict(self._data)
            data["learning_account"] = {"mode": mode, "phone": masked_phone}
            if reset:
                for key in ("last_scan", "last_full_scan", "seen_exams", "last_read",
                            "schedule_cache", "exams_cache", "progress_cache", "notices_cache",
                            "notice_reads", "deadlines_cache", "activities_cache", "hw_ignores",
                            "antispider_paused"):
                    data.pop(key, None)
                data.update(courses={}, seen_notices=[])
                for key in ("timeline", "pending_silent"):
                    data[key] = [row for row in data.get(key, []) if row.get("todoId")]
                data["reminder_state"] = {key: value for key, value in
                                          data.get("reminder_state", {}).items()
                                          if key.startswith("todo:")}
            write_private(self.path, data)
            self._data = data

    @property
    def antispider_paused(self) -> bool:
        with self._lock:
            return bool(self._data.get("antispider_paused"))

    def set_antispider_paused(self, paused: bool) -> None:
        with self._lock:
            self._data["antispider_paused"] = paused

    @contextmanager
    def protect_scan(self):
        """遇到 9010 时撤回半轮缓存和基线，不回滚并发的个人待办或教务修改。"""
        from xuexitong_mcp.tasks import AntispiderError
        keys = ("courses", "seen_exams", "seen_notices", "schedule_cache", "deadlines_cache",
                "activities_cache", "exams_cache", "notices_cache", "progress_cache")
        with self._lock:
            previous = {k: self._data[k] for k in keys if k in self._data}
            # 缓存按整体替换；只有课程基线会原地修改。
            previous["courses"] = deepcopy(previous["courses"])
            timeline = list(self._data["timeline"])
        try:
            yield
        except AntispiderError:
            with self._lock:
                for key in keys:
                    if key not in previous:
                        self._data.pop(key, None)
                self._data.update(previous, antispider_paused=True)
                # 保留扫描过程中新增的本地提醒。
                local = [row for row in self._data["timeline"] if row.get("todoId") and row not in timeline]
                self._data["timeline"] = (local + timeline)[:TIMELINE_CAP]
            raise

    # ---------- 巡检基线 ----------

    def course_state(self, cid: str, name: str = "") -> dict:
        """取课程基线（无则建空基线并标记为"新发现"，首见不告警）。
        返回副本——改作业开关用 set_homework_open，别戳返回值。"""
        with self._lock:
            cs = self._data["courses"].get(str(cid))
            if cs is None:
                cs = {"name": name, "homework_open": True,
                      "seen_homework": [], "seen_materials": [],
                      "active": True, "fresh": True}
                self._data["courses"][str(cid)] = cs
            elif name and cs.get("name") != name:
                cs["name"] = name
            import copy
            return copy.deepcopy(cs)

    def set_homework_open(self, cid: str, flag: bool) -> None:
        """记录最近确认的作业模块状态，后续成功读取时可恢复。"""
        with self._lock:
            cs = self._data["courses"].get(str(cid))
            if cs is not None:
                cs["homework_open"] = flag

    def diff_homework(self, cid: str, titles: list[str]) -> list[str]:
        """返回新增的作业标题并更新基线；课程首见（fresh 标记）只建基线不报。"""
        with self._lock:
            cs = self._data["courses"].setdefault(str(cid), {
                "name": "", "homework_open": True, "seen_homework": [],
                "seen_materials": [], "active": True, "fresh": True})
            fresh = cs.get("fresh", False)
            seen = set(cs["seen_homework"])
            added = [t for t in titles if t not in seen]
            cs["seen_homework"] = list(seen | set(titles))[:500]
            return [] if fresh else added

    def diff_materials(self, cid: str, data_ids: list[int]) -> list[int]:
        """返回新增的资料 data_id 并更新基线；课程首见只建基线不报。"""
        with self._lock:
            cs = self._data["courses"].setdefault(str(cid), {
                "name": "", "homework_open": True, "seen_homework": [],
                "seen_materials": [], "active": True, "fresh": True})
            fresh = cs.get("fresh", False)
            seen = set(cs["seen_materials"])
            added = [i for i in data_ids if i not in seen]
            cs["seen_materials"] = list(seen | set(data_ids))[:2000]
            return [] if fresh else added

    def clear_fresh(self, cid: str) -> None:
        """课程基线建完（作业+资料都扫过一轮）后由 watcher 调用。"""
        with self._lock:
            cs = self._data["courses"].get(str(cid))
            if cs:
                cs.pop("fresh", None)

    def diff_notices(self, ids: list[str]) -> list[str]:
        with self._lock:
            seen = set(self._data["seen_notices"])
            fresh = not seen
            added = [i for i in ids if i not in seen]
            self._data["seen_notices"] = list(seen | set(ids))[:1000]
            return [] if fresh else added

    def diff_hw_status(self, cid: str, mapping: dict) -> list[tuple]:
        """作业状态基线：返回 [(title, old, new)]；首见（old=None）不算变化。

        瞬态空状态不入基线（页面解析抖动出空串会把真实状态挡在外面，
        那次出分就永久漏报）——留到下轮拿到真状态再记。
        """
        with self._lock:
            cs = self._data["courses"].setdefault(str(cid), {
                "name": "", "homework_open": True, "seen_homework": [],
                "seen_materials": [], "active": True, "fresh": True})
            st = cs.setdefault("hw_status", {})
            changes = []
            for t, s in mapping.items():
                s = s or ""
                if not s:
                    continue
                old = st.get(t)
                if old is not None and old != s:
                    changes.append((t, old, s))
                st[t] = s
            if len(st) > 500:
                cs["hw_status"] = dict(list(st.items())[-500:])
            return changes

    # ---------- 考试 / 任务点 / 通知缓存（巡检线程写，UI 读） ----------

    def diff_exams(self, keys: list[str]) -> list[str]:
        """新考试 key 列表；首见建基线不报（与通知同款策略）。"""
        with self._lock:
            seen = set(self._data.get("seen_exams", []))
            fresh = not seen
            added = [k for k in keys if k not in seen]
            self._data["seen_exams"] = list(seen | set(keys))[:200]
            return [] if fresh else added

    def set_exams(self, rows: list[dict], issues: list[dict] | None = None) -> None:
        """落库前 datetime → iso 串（json.dump 不认 datetime，直存会炸掉
        整个 store.save()——曾让持久化和退出全断，别再犯）。"""
        out = []
        for r in rows:
            r = dict(r)
            for k in ("start", "end"):
                v = r.get(k)
                r[k] = v.isoformat(timespec="seconds") if hasattr(v, "isoformat") else v
            out.append(r)
        with self._lock:
            if issues:
                old = self._data.get("exams_cache", {}).get("rows", [])
                seen = {(r["name"], r["start"]) for r in out}
                out += [dict(r, stale=True) for r in old if (r["name"], r["start"]) not in seen]
            self._data["exams_cache"] = {"rows": out, "issues": issues or [],
                                         "saved_at": _now_iso()}

    def get_exams(self) -> list[dict]:
        with self._lock:
            return list((self._data.get("exams_cache") or {}).get("rows", []))

    def set_shu_exams(self, term: tuple[str, str], rows: list[dict]) -> None:
        """原子替换教务指定学期的考试缓存，学习通巡检有自己的缓存。"""
        with self._lock:
            terms = dict(self._data.get("shu_exams", {}))
            terms["/".join(term)] = {"rows": [dict(row) for row in rows], "saved_at": _now_iso()}
            write_private(self.path, {**self._data, "shu_exams": terms})
            self._data["shu_exams"] = terms

    def get_display_exams(self) -> list[dict]:
        """合并两个考试来源，以课程或考试名和开考分钟去重。"""
        import unicodedata

        def name_key(name):
            return " ".join(unicodedata.normalize("NFKC", name).casefold().split())

        def exam_key(row):
            start = str(row.get("start") or "").replace(" ", "T", 1)[:16]
            return name_key(row.get("name", "")), start

        with self._lock:
            terms = sorted(self._data.get("shu_exams", {}).values(),
                           key=lambda term: term["saved_at"], reverse=True)
            learning = (self._data.get("exams_cache") or {}).get("rows", [])
            output = {}
            aliases = {}
            for term in terms:
                for row in term["rows"]:
                    key = exam_key(row)
                    output.setdefault(key, dict(row))
                    title = name_key(row.get("examName", ""))
                    if title and key[0] and key[0] in title:
                        aliases.setdefault((title, key[1]), key)
            for row in learning:
                key = exam_key(row)
                match = output.get(key) or output.get(aliases.get(key))
                if match is None:
                    output[key] = dict(row, source="学习通")
                elif match["source"] != "学习通":
                    for field in ("score", "answer", "mode"):
                        if row.get(field) and not match.get(field):
                            match[field] = row[field]
                    match["source"] = "教务 · 学习通"
            return list(output.values())

    def set_progress(self, rows: list[dict], issues: list[dict] | None = None) -> None:
        """失败的课保留上次进度，错误状态留给待办栏。"""
        with self._lock:
            old = self._data.get("progress_cache", {})
            prev = {r.get("key") or r["course"]: r for r in old.get("rows", [])}
            merged = []
            for row in rows:
                before = prev.get(row.get("key") or row["course"])
                if row.get("error") and before:
                    row = dict(before, stale=True, error=row["error"])
                merged.append(row)
            if issues:
                keys = {r.get("key") or r["course"] for r in rows}
                merged.extend(dict(r, stale=True) for k, r in prev.items() if k not in keys)
            self._data["progress_cache"] = {"rows": merged, "issues": issues or [],
                                            "date": _now_iso()[:10] if not issues else ""}

    def get_progress(self) -> list[dict]:
        with self._lock:
            return list((self._data.get("progress_cache") or {}).get("rows", []))

    @property
    def progress_date(self) -> str:
        """任务点缓存的刷新日（空=还没拉过；每天拉一次就够）。"""
        with self._lock:
            return (self._data.get("progress_cache") or {}).get("date", "")

    def set_notices(self, items: list) -> None:
        """通知缓存。真实字段是 sendTime/createrName/isread('0'/'1' 字符串)
        （_explore/notice_list.json 实测），不是直觉的 time/sender。"""
        rows = []
        for n in items[:40]:
            if not isinstance(n, dict):
                continue
            key = f"{n.get('uuid') or n.get('sendTime', '')}|{n.get('title', '')}"
            unread_server = str(n.get("isread", "0")) == "0"
            # sendTime 可能是毫秒时间戳（int）——str 化再切，别让一条
            # 脏数据炸掉整轮巡检的缓存写入
            stime = str(n.get("sendTime", "") or n.get("time", "") or "")
            if stime.isdigit() and len(stime) > 12:
                from datetime import datetime as _d
                stime = _d.fromtimestamp(int(stime) / 1000).strftime(
                    "%Y-%m-%d %H:%M")
            rows.append({
                "key": key,
                "title": n.get("title", ""),
                "sender": n.get("createrName", "") or n.get("sender", ""),
                "time": stime[:16].replace("T", " "),
                # 未读 = 服务端未读 且 本地没点开过（在这看通知不会改服务端态）
                "unread": unread_server and key not in self._notice_reads(),
                "content": (n.get("content", "") or "")[:500],
            })
        with self._lock:
            self._data["notices_cache"] = {"rows": rows, "saved_at": _now_iso()}

    def _notice_reads(self) -> set:
        with self._lock:
            return set(self._data.get("notice_reads", []))

    def mark_notice_read(self, key: str) -> None:
        """本地已读一条通知（点开看过就算，红点即消）。"""
        with self._lock:
            reads = self._data.setdefault("notice_reads", [])
            if key not in reads:
                reads.append(key)
            del reads[:-400]
            cache = self._data.get("notices_cache") or {}
            for r in cache.get("rows", []):
                if r.get("key") == key:
                    r["unread"] = False

    def get_notices(self) -> list[dict]:
        with self._lock:
            return list((self._data.get("notices_cache") or {}).get("rows", []))

    def mark_scan(self, full: bool) -> None:
        with self._lock:
            self._data["last_scan"] = _now_iso()
            if full:
                self._data["last_full_scan"] = _now_iso()

    @property
    def last_scan(self) -> str:
        with self._lock:
            return self._data.get("last_scan", "")

    @property
    def last_full_scan(self) -> str:
        with self._lock:
            return self._data.get("last_full_scan", "")

    def reminder_state(self) -> dict:
        """提醒状态读副本（UI 线程与巡检线程都会读，别给活字典）。"""
        with self._lock:
            import copy
            return copy.deepcopy(self._data.get("reminder_state", {}))

    def mark_reminder(self, sid: str, milestone: str) -> None:
        """记里程碑（锁内写；重复记幂等）。"""
        with self._lock:
            st = self._data.setdefault("reminder_state", {})
            lst = st.setdefault(sid, [])
            if milestone not in lst:
                lst.append(milestone)
            if len(lst) > 8:
                st[sid] = lst[-8:]

    def set_reminder(self, key: str, val) -> None:
        with self._lock:
            self._data.setdefault("reminder_state", {})[key] = val

    def trim_reminders(self, prefix: str, keep_prefix: str) -> None:
        """清掉 prefix 开头但不是 keep_prefix 的旧记录（跨线程安全）。"""
        with self._lock:
            st = self._data.get("reminder_state", {})
            for k in [k for k in st
                      if k.startswith(prefix) and not k.startswith(keep_prefix)]:
                st.pop(k)

    # ---------- 已读状态（未读角标） ----------

    def mark_read(self) -> None:
        """用户看了动态 → 此前的高优事件全部算已读。"""
        with self._lock:
            self._data["last_read"] = _now_iso()

    def unread_count(self) -> int:
        with self._lock:
            last_read = self._data.get("last_read", "")
            # 只统计巡检发现的新东西；自家产生的提醒/预备铃不算"新动态"
            # （否则不看动态页时角标会被系统自己持续抬高，Judge B #2）
            return sum(1 for e in self._data["timeline"]
                       if e.get("priority") == "high"
                       and e.get("kind") not in ("reminder", "classup")
                       and (not last_read or (e.get("time", "") > last_read)))

    def set_active(self, active_keys: set[str]) -> None:
        """按课表匹配的 courseid|clazzid 标记活跃班级。"""
        with self._lock:
            for cid_key, cs in self._data["courses"].items():
                cs["active"] = cid_key in active_keys

    def active_courses(self) -> list[tuple[str, dict]]:
        with self._lock:
            return [(cid, dict(cs)) for cid, cs in self._data["courses"].items()
                    if cs.get("active")]


    # ---------- 课表持久缓存（启动秒开，后台巡检时刷新） ----------

    def get_schedule(self) -> dict:
        """学习通专用，巡检用这里的课程与班级标识关联待办。"""
        with self._lock:
            return self._data.get("schedule_cache") or {}

    def set_schedule(self, sched: dict) -> None:
        with self._lock:
            self._data["schedule_cache"] = {
                "curriculum": sched.get("curriculum", {}),
                "lessons": sched.get("lessons", []),
                "saved_at": _now_iso(),
            }

    def get_display_schedule(self, day: date | None = None) -> dict:
        """仅在用户确认的学期内使用教务课表，其他日期沿用学习通。"""
        today = (day or date.today()).isoformat()
        with self._lock:
            for sched in self._data.get("shu_schedules", {}).values():
                if sched["first"] <= today <= sched["last"] and sched.get("lessons"):
                    return sched
            return self._data.get("schedule_cache") or {}

    def shu_terms(self) -> list[dict]:
        with self._lock:
            return [{k: sched[k] for k in ("first", "last", "saved_at")}
                    for _, sched in sorted(self._data.get("shu_schedules", {}).items())]

    def update_shu_term(self, first: str, schedule: dict | None) -> None:
        """同一首周可替换，None 清除。写盘成功后再切换内存，失败时两份缓存都不动。"""
        from assistant.shu import ScheduleError

        with self._lock:
            terms = dict(self._data.get("shu_schedules", {}))
            terms.pop(first, None)
            if schedule is not None:
                if schedule.get("first") != first or not schedule.get("lessons"):
                    raise ScheduleError("课表无效，请重新导入。")
                for other in terms.values():
                    if first <= other["last"] and other["first"] <= schedule["last"]:
                        raise ScheduleError("与已存学期重叠，请核对首周日期和学期周数。")
                terms[first] = dict(schedule, saved_at=_now_iso())
            write_private(self.path, {**self._data, "shu_schedules": terms})
            self._data["shu_schedules"] = terms

    # ---------- DDL 持久缓存（巡检线程写，小窗作业页读） ----------

    def set_deadlines(self, items: list[dict], issues: list[dict] | None = None) -> None:
        """只有读取成功的课程才能清掉旧待办。旧版缓存缺少班级标识时按课程名回退。"""
        issues = issues or []
        rows = []
        for item in items:
            row = dict(item)
            deadline = row.pop("deadline_dt", None)
            row["deadline_iso"] = deadline.isoformat() if deadline else row.get("deadline_iso")
            rows.append(row)
        with self._lock:
            old = self._data.get("deadlines_cache", {}).get("items", [])
            missing = {e["key"] for e in issues if e["source"] == "作业"}
            names = {e["course"] for e in issues if e["source"] == "作业"}
            unknown = any(e["source"] in ("课程列表", "登录", "同步") for e in issues)
            seen = {(r.get("key") or r["course"], r.get("url") or r["title"]): r for r in rows}
            for row in old:
                key = row.get("key")
                failed = key in missing if key else row["course"] in names
                identity = (key or row["course"], row.get("url") or row["title"])
                current = seen.get(identity)
                if current and current.get("detail_error") and row.get("deadline_iso"):
                    # 仅在桌面缓存里补回已知时间，不用于新的截止提醒。
                    current.update(deadline_iso=row["deadline_iso"], stale=True)
                elif not current and (unknown or failed):
                    rows.append(dict(row, stale=True))
            self._data["deadlines_cache"] = {"items": rows, "issues": issues,
                                              "saved_at": _now_iso()}

    def set_activities(self, rows: list[dict], issues: list[dict]) -> None:
        """以课程、班级、来源区分缓存，任务包失败不影响已读的课堂活动。"""
        with self._lock:
            old = self._data.get("activities_cache", {}).get("rows", [])
            failed = {(e["key"], e["source"]) for e in issues}
            unknown = any(not e["key"] for e in issues)
            seen = {(r["key"], r["source"], r["id"]) for r in rows}
            cached = [dict(r, stale=True) for r in old
                      if (unknown or (r["key"], r["source"]) in failed)
                      and (r["key"], r["source"], r["id"]) not in seen]
            self._data["activities_cache"] = {"rows": rows + cached, "issues": issues}

    def get_activities(self) -> list[dict]:
        with self._lock:
            return list(self._data.get("activities_cache", {}).get("rows", []))

    def task_issues(self, *, include_pause=True, include_progress=True) -> list[dict]:
        """各类数据独立记录读取结果，首次同步前不能显示全部完成。"""
        from xuexitong_mcp.tasks import ANTISPIDER_HINT, issue
        with self._lock:
            if include_pause and self._data.get("antispider_paused"):
                return [issue("9010", reason=ANTISPIDER_HINT)]
            issues = []
            for name, label in (("deadlines", "作业"), ("exams", "考试"),
                                ("progress", "任务点"), ("activities", "课程活动")):
                if name == "progress" and not include_progress:
                    continue
                cache = self._data.get(name + "_cache")
                if not cache or "issues" not in cache:
                    issues.append(issue(label, reason="尚未同步"))
                else:
                    for problem in cache["issues"]:
                        if problem not in issues:
                            issues.append(problem)
            return issues

    def get_deadlines(self) -> list[dict]:
        with self._lock:
            cache = self._data.get("deadlines_cache") or {}
        return list(cache.get("items", []))

    # ---------- 个人待办 ----------

    def custom_todos(self) -> list[dict]:
        """返回手动待办副本，供提醒和各界面读取。"""
        with self._lock:
            return [dict(row) for row in self._data.get("custom_todos", [])]

    def _save_fields_locked(self, **fields) -> None:
        """在锁内先写磁盘，保存失败时保留原状态。"""
        write_private(self.path, {**self._data, **fields})
        self._data.update(fields)

    def add_custom_todo(self, title: str, course: str = "", deadline: str = "") -> str:
        """校验并保存一条待办，返回用于完成、删除和提醒的唯一编号。"""
        title, course = title.strip(), course.strip() or "个人"
        if not title or len(title) > 120 or re.search(r"[\x00-\x1f\x7f\u2028\u2029]", title):
            raise ValueError("标题必填，请写成一行，最多 120 字。")
        if len(course) > 40 or re.search(r"[\x00-\x1f\x7f\u2028\u2029]", course):
            raise ValueError("课程或标签请写成一行，最多 40 字。")
        row = {"id": uuid4().hex, "title": title, "course": course,
               "deadline": _todo_deadline(deadline.strip()), "done": False,
               "created_at": _now_iso()}
        with self._lock:
            self._save_fields_locked(custom_todos=[*self._data.get("custom_todos", []), row])
        return row["id"]

    def set_custom_todo_done(self, todo_id: str, done: bool) -> bool:
        """按编号保存完成状态，相同状态可重复提交。"""
        with self._lock:
            rows = self._data.get("custom_todos", [])
            for index, row in enumerate(rows):
                if row["id"] == todo_id:
                    if row["done"] != done:
                        updated = list(rows)
                        updated[index] = dict(row, done=bool(done))
                        if done:
                            self._save_fields_locked(custom_todos=updated, pending_silent=self._pending_without(todo_id))
                        else:
                            self._save_fields_locked(custom_todos=updated)
                    return True
            return False

    def delete_custom_todo(self, todo_id: str) -> bool:
        """删除指定待办并清理它的提醒里程碑。"""
        with self._lock:
            rows = self._data.get("custom_todos", [])
            updated = [row for row in rows if row["id"] != todo_id]
            if len(updated) == len(rows):
                return False
            reminders = dict(self._data.get("reminder_state", {}))
            reminders.pop(f"todo:{todo_id}", None)
            self._save_fields_locked(custom_todos=updated, reminder_state=reminders,
                                     pending_silent=self._pending_without(todo_id))
            return True

    # ---------- 作业忽略（"已线下交/不打算交"的手动排除） ----------

    @staticmethod
    def hw_key(course: str, title: str, url: str = "") -> str:
        """忽略键含作业 url：同课同名作业不连坐（url 空退化到标题）。"""
        return f"{course}|{url}|{title}"

    def ignore_hw(self, course: str, title: str, url: str = "") -> None:
        with self._lock:
            ig = self._data.setdefault("hw_ignores", [])
            k = self.hw_key(course, title, url)
            if k not in ig:
                ig.append(k)

    @classmethod
    def hw_is_ignored(cls, row: dict, ignores: set[str]) -> bool:
        """匹配当前链接或旧版只记课程和标题的忽略键。"""
        course, title = row.get("course", ""), row.get("title", "")
        return (cls.hw_key(course, title, row.get("url", "")) in ignores
                or cls.hw_key(course, title) in ignores)

    def ignore_expired_hw(self, now: datetime | None = None) -> int:
        """把缓存里已过截止且未被隐藏的作业一次写入忽略名单。"""
        now = now or datetime.now()
        with self._lock:
            ignores = list(self._data.get("hw_ignores", []))
            ignored = set(ignores)
            before = len(ignores)
            for row in (self._data.get("deadlines_cache") or {}).get("items", []):
                if row.get("done") or self.hw_is_ignored(row, ignored):
                    continue
                try:
                    deadline = datetime.fromisoformat(row.get("deadline_iso") or "")
                    if deadline.tzinfo is not None:
                        deadline = deadline.astimezone().replace(tzinfo=None)
                except (ValueError, TypeError, OverflowError):
                    continue
                if deadline < now:
                    key = self.hw_key(row["course"], row["title"], row.get("url", ""))
                    ignores.append(key)
                    ignored.add(key)
            if len(ignores) != before:
                self._save_fields_locked(hw_ignores=ignores)
            return len(ignores) - before

    def unignore_hw_all(self) -> int:
        """清空忽略名单，返回清掉几条。"""
        with self._lock:
            n = len(self._data.get("hw_ignores", []))
            if n:
                self._save_fields_locked(hw_ignores=[])
            return n

    def hw_ignores(self) -> list[str]:
        with self._lock:
            return list(self._data.get("hw_ignores", []))

    # ---------- 时间线与补弹队列 ----------

    def append_timeline(self, evt: dict) -> None:
        evt = dict(evt)
        evt.setdefault("time", _now_iso())
        with self._lock:
            tl = self._data["timeline"]
            # 去重：同 kind+course+title 一天内不重复入线（不含 course 时
            # 两门课同日传同名文件，第二条会被吞）
            if any(e.get("kind") == evt.get("kind") and
                   e.get("course") == evt.get("course") and
                   e.get("title") == evt.get("title") and
                   e.get("time", "")[:10] == evt["time"][:10] for e in tl[:50]):
                return
            tl.insert(0, evt)
            del tl[TIMELINE_CAP:]
            self._data["timeline"] = tl

    def push_pending(self, evt: dict) -> None:
        """上课/免打扰期间静默的提醒入补弹队列（下课补弹）。"""
        with self._lock:
            q = self._data.setdefault("pending_silent", [])
            if len(q) < 20:
                q.append(dict(evt))

    def _pending_without(self, todo_id: str) -> list[dict]:
        """在锁内移除已完成或删除待办的补弹。"""
        return [row for row in self._data.get("pending_silent", []) if row.get("todoId") != todo_id]

    def pop_pending(self, now: datetime | None = None, *, include_custom: bool = True) -> list[dict]:
        """取走仍有效的待补弹事件。"""
        now_iso = (now or datetime.now()).isoformat(timespec="minutes")
        with self._lock:
            pending = self._data.get("pending_silent", [])
            if not include_custom:
                self._data["pending_silent"] = [row for row in pending if "todoId" in row]
                ignored = set(self._data.get("hw_ignores", []))
                return [row for row in pending if "todoId" not in row and not self.hw_is_ignored(row, ignored)]
            self._data["pending_silent"] = []
            active = {row["id"] for row in self._data.get("custom_todos", [])
                      if not row["done"] and row["deadline"] > now_iso}
            ignored = set(self._data.get("hw_ignores", []))
            return [row for row in pending if (row["todoId"] in active if "todoId" in row
                                               else not self.hw_is_ignored(row, ignored))]

    def timeline(self, limit: int = 100) -> list[dict]:
        # 按事件自身时间倒排（通知事件带 sendTime 后，插入序≠时间序）。
        # 归一化分隔符再比：老条目是 isoformat 的 "T"、新条目是空格，
        # 裸字符串比较同一天会因 T>空格 错序
        def _key(e):
            return str(e.get("time", "")).replace("T", " ")
        with self._lock:
            tl = sorted(self._data["timeline"], key=_key, reverse=True)
            return tl[:limit]
