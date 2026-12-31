# -*- coding: utf-8 -*-
"""巡检引擎：定时扫学习通 → 增量对比 → 分级事件。

教务同步由设置页和命令行手动发起，与学习通巡检、考试基线互相独立。

扫描范围策略（控请求量，做温和人类）：
  全量基线扫：所有课程（建基线用，每天最多 1 次）
  常规轮巡：只扫"活跃课程"= 当前学期课表里的课 ∪ 通知中心
  常规巡检复用每课的作业列表，另读作业详情、课堂活动、任务包和资料区
调度由上层（app.py 的 QTimer 或 CLI while）驱动，本模块只做一轮。
"""
import logging
import time

from .classify import (classify_exam, classify_homework, classify_hw_status,
                       classify_material, classify_notice,
                       material_is_homeworkish, probe_dir)
from xuexitong_mcp.activities import read_activities
from xuexitong_mcp.client import AntispiderError, HomeworkUnavailable
from xuexitong_mcp.tasks import (course_key, issue, read_courses, read_exams,
                                 read_progress, selected_courses)
from .snapshot import active_course_names
from .store import Store

log = logging.getLogger("watcher")

def pretty_name(raw: str) -> str:
    """清理学习通文件名的 URL 编码残留（+ 和 %2B 等）。"""
    import urllib.parse
    n = raw.replace("+", " ")
    try:
        n = urllib.parse.unquote(n)
    except Exception:
        pass
    return " ".join(n.split())


def _parse_send_time(raw) -> float:
    """通知 sendTime（"2026-09-20 10:49:46" 或毫秒时间戳，含数字字符串）→ epoch 秒，失败 0。"""
    try:
        if isinstance(raw, (int, float)) and raw > 1e12:
            return raw / 1000.0
        s = str(raw or "").strip().replace("T", " ")
        if not s:
            return 0.0
        if s.isdigit() and len(s) > 12:   # 字符串形式的毫秒时间戳
            return int(s) / 1000.0
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                import datetime as _dt
                return _dt.datetime.strptime(s[:19], fmt).timestamp()
            except ValueError:
                continue
    except Exception:
        pass
    return 0.0


class Event(dict):
    """巡检产物：一条值得用户知道的变化。"""

    @property
    def high(self) -> bool:
        return self.get("priority") == "high"


class Watcher:
    """一轮巡检 = scan_once()；事件通过 on_events 回调送出。"""

    def __init__(self, client, store: Store, probe_download: bool = True,
                 max_courses_per_scan: int = 40):
        self.client = client          # xuexitong_mcp.client.ChaoxingClient
        self.store = store
        self.probe_download = probe_download   # medium 资料是否下载读内容确认
        self.max_courses = max_courses_per_scan
        self.on_events = None         # callable(list[Event])，UI/CLI 注入
        self.fresh_deadlines = []    # 提醒只使用本轮确认的截止时间
        self._record_events = True    # 全量扫往年课时置 False：只建基线不入线

    # ---------- 主流程 ----------

    def scan_once(self, full: bool = False,
                  stop_check=None) -> list[Event]:
        """跑一轮。full=True 扫全部课程（建基线/每日重扫），False 只扫活跃课。

        stop_check() 返回 True 时尽快收尾退出（用户退出程序时用）。
        """
        self.fresh_deadlines = []
        if self.store.antispider_paused:
            return []
        try:
            with self.store.protect_scan():
                return self._scan_once(full, stop_check)
        except AntispiderError:
            self.fresh_deadlines = []
            return []

    def _scan_once(self, full, stop_check):
        events: list[Event] = []
        try:
            lg = self.client.ensure_login()
            if not lg.ok:  # ensure_login 内部已兜异常，这里必须显式判结果
                self._failed_login()
                return events
        except AntispiderError:
            raise
        except Exception:
            self._failed_login()
            return events

        # 常规巡检、待办和章节进度使用相同的课表范围。
        scope_issues = self._sync_schedule()
        courses, problems = read_courses(self.client)
        lessons = self.store.get_schedule().get("lessons", [])
        active = selected_courses(courses, lessons=lessons)
        active_keys = {course_key(c) for c in active}
        targets = courses if full else active[:self.max_courses]
        if not full and not lessons:
            targets = []  # 无课表时仍查询全部待办，但跳过资料扫描。

        scanned = {}
        for c in targets:
            if stop_check and stop_check():
                log.info("收到退出请求，本轮扫描提前收尾")
                return events
            try:
                # 全量扫的目的是给往年课建基线；非本学期课的事件只会
                # 污染动态页和未读角标（"模拟电子技术基础"实锤）。
                self._record_events = course_key(c) in active_keys
                events += self._scan_course(c, scanned)
            except AntispiderError:
                raise
            except Exception:
                log.warning("课程 %s 扫描失败，保留已读数据", c.get("name"))
            finally:
                self._record_events = True
            time.sleep(0.8)   # 课间小歇，别像机器

        if stop_check and stop_check():
            return events
        if lessons and active_keys and not problems:
            self.store.set_active(active_keys)
        self._refresh_course_tasks(active, issues=scope_issues + problems,
                                   stop_check=stop_check, scanned=scanned)
        if stop_check and stop_check():
            return events
        events += self._scan_exams()
        events += self._scan_notices()
        if full or not self.store.progress_date:
            self.refresh_progress(stop_check, courses, issues=problems)
        self.store.mark_scan(full=full)
        if events and self.on_events:
            try:
                self.on_events(events)
            except Exception as e:
                log.warning("事件回调失败：%s", e)
        return events

    _cid = staticmethod(course_key)

    def _sync_schedule(self, refresh=False) -> list[dict]:
        """确定本学期课程范围。没有可用课表时明确告知查询范围。"""
        try:
            sched = self.client.fetch_schedule_full(refresh=refresh)
            if sched.get("lessons"):
                self.store.set_schedule(sched)
                return []
        except AntispiderError:
            raise
        except Exception:
            pass
        reason = "不可用，已用上次课表" if active_course_names(self.store) else "不可用，已查询全部课程"
        return [issue("课表", reason=reason)]

    def _failed_login(self) -> None:
        """登录失败时保留上次待办，提醒用户重新同步。"""
        self.fresh_deadlines = []
        log.warning("登录失败，保留上次待办")
        problems = [issue("登录", reason="请到「详情 → 设置 → 学习通账号」登录")]
        self.store.set_deadlines([], problems)
        self.store.set_exams([], problems)
        self.store.set_progress([], problems)
        self.store.set_activities([], problems)

    def _refresh_course_tasks(self, courses, *, issues, refresh=False, stop_check=None,
                              scanned=None) -> None:
        """常规巡检复用本轮作业列表，手动刷新时跳过短缓存。"""
        self.fresh_deadlines = []
        if scanned is None:
            scanned = {}
        try:
            self.fresh_deadlines = self.client.fetch_deadline_overview(
                horizon_days=None, courses=courses, issues=issues, refresh=refresh,
                stop_check=stop_check, scanned=scanned)
        except InterruptedError:
            return
        except AntispiderError:
            raise
        except Exception:
            issues.append(issue("同步"))
        # 作业列表成功（含明确空列表）即可自愈；详情失败不代表作业模块关闭。
        for c in courses:
            cid = self._cid(c)
            hw = scanned.get(cid)
            if isinstance(hw, dict) and isinstance(hw.get("items"), list):
                self.store.course_state(cid, c.get("name", ""))
                self.store.set_homework_open(cid, True)
        self.store.set_deadlines(self.fresh_deadlines, issues)
        try:
            rows, errors = read_activities(self.client, courses, stop_check)
        except InterruptedError:
            return
        errors.extend(problem for problem in issues if problem["source"] == "课程列表")
        self.store.set_activities(rows, errors)

    def refresh_tasks(self, stop_check=None) -> None:
        """手动重试，只刷新待办相关来源，不重扫资料和通知。"""
        self.fresh_deadlines = []
        try:
            with self.store.protect_scan():
                self._refresh_tasks(stop_check)
        except AntispiderError:
            self.fresh_deadlines = []

    def _refresh_tasks(self, stop_check):
        try:
            logged_in = self.client.ensure_login().ok
        except AntispiderError:
            raise
        except Exception:
            logged_in = False
        if not logged_in:
            self._failed_login()
            return
        scope_issues = []
        if not active_course_names(self.store) or any(
                e["source"] == "课表" for e in self.store.task_issues(include_pause=False)):
            scope_issues = self._sync_schedule(refresh=True)
        courses, problems = read_courses(self.client, refresh=True)
        active = selected_courses(courses, lessons=self.store.get_schedule().get("lessons", []))
        self._refresh_course_tasks(active, issues=scope_issues + problems, refresh=True,
                                   stop_check=stop_check)
        if not (stop_check and stop_check()):
            self._scan_exams(manual=True)
            # 章节进度交给正常巡检或考试页单独刷新，不影响这次待办重试。
            issues = self.store.task_issues(include_pause=False, include_progress=False)
            if not issues and not (stop_check and stop_check()):
                self.store.set_antispider_paused(False)

    # ---------- 单课扫描 ----------

    def _scan_course(self, c: dict, scanned: dict) -> list[Event]:
        events: list[Event] = []
        cid, cname = self._cid(c), c.get("name", "")

        # 1) 作业列表 diff（新增 + 状态变化→出分/打回）
        hw_state = self.store.course_state(cid, cname)
        # 旧关闭标记仅作提示。截止看板本来就会逐课读作业，把重试提前到
        # 巡检阶段可恢复新增/出分检测，并继续共享本轮唯一一次列表请求。
        try:
            scanned[cid] = None
            hw = self.client.fetch_homework(c, refresh=not hw_state.get("homework_open", True))
            if not isinstance(hw.get("items"), list):
                raise ValueError("未能识别作业列表")
            scanned[cid] = hw
            self.store.set_homework_open(cid, True)
        except HomeworkUnavailable:
            self.store.set_homework_open(cid, False)
        else:
            items = hw["items"]
            titles = [it.get("title", "") for it in items]
            for t in self.store.diff_homework(cid, titles):
                if not t:
                    continue
                verdict = classify_homework(t, "")
                events.append(self._evt("homework", cname, t, verdict))
            for title, old, new in self.store.diff_hw_status(
                    cid, {it.get("title", ""): it.get("status", "") for it in items}):
                verdict = classify_hw_status(old, new)
                if not verdict:
                    continue
                detail = f"{old} → {new}"
                if verdict["tag"] == "出分":
                    detail = self._score_detail(c, hw, title) or detail
                events.append(self._evt("hwscore", cname, title, verdict,
                                        detail=detail))

        # 2) 资料区 diff（depth 2 递归，空关键词=全量）
        mats: list[dict] = []
        mats_ok = True
        try:
            mats = self.client.fetch_materials_recursive(c, "", max_depth=2)
        except AntispiderError:
            raise
        except Exception as e:
            mats_ok = False
            log.warning("资料区读取失败 %s：%s", cname, e)
        by_id = {m["data_id"]: m for m in mats}
        added_ids = self.store.diff_materials(cid, [m["data_id"] for m in mats])
        for did in added_ids:
            m = by_id.get(did, {})
            name = pretty_name(m.get("path") or m.get("name") or f"新文件#{did}")
            verdict = classify_material(name, cname)
            events.append(self._evt("material", cname, name, verdict,
                                    data_id=did, course_obj=c))
        # 首见课基线只在作业+资料两处都真正读到后才清，首轮网络抖动不清，
        # 下轮重试（否则空 seen + 已清 fresh = 下轮全部文件误报）
        if mats_ok:
            self.store.clear_fresh(cid)
        return events

    # ---------- 通知中心 ----------

    def _scan_notices(self) -> list[Event]:
        events: list[Event] = []
        try:
            items = self.client.fetch_notices(limit=30)
        except AntispiderError:
            raise
        except Exception as e:
            log.warning("通知拉取失败：%s", e)
            return events
        if not isinstance(items, list):
            items = items.get("items", []) if isinstance(items, dict) else []
        self.store.set_notices(items)   # 通知 tab 的缓存（读失败保旧）
        by_key: dict[str, dict] = {}
        for n in items:
            # 真实字段 sendTime/createrName（_explore/notice_list.json 实测），
            # time/sender 不存在——用错字段 diff key 会退化成纯标题去重
            key = f"{n.get('uuid') or n.get('sendTime', '')}|{n.get('title', '')}"
            by_key[key] = n
        for key in self.store.diff_notices(list(by_key.keys())):
            n = by_key.get(key, {})
            # 事件时间用通知自己的 sendTime（全用扫描时刻会让动态页
            # 一整页同一个时间戳）；接口拉的是"最近100条"，会混进
            # 上学期的旧通知——超过 14 天的不算新动态（已标记已读）
            sent = _parse_send_time(n.get("sendTime", ""))
            if sent and ((time.time() - sent) > 14 * 86400
                         or (sent - time.time()) > 86400):
                continue   # 超 14 天的旧通知/预发到 1 天后的通知都不算新动态
            sender = n.get("createrName", "") or n.get("sender", "")
            verdict = classify_notice(n.get("title", ""), sender,
                                      n.get("content", ""))
            extra = {}
            if sent:
                extra["time"] = time.strftime("%Y-%m-%d %H:%M:%S",
                                              time.localtime(sent))
            events.append(self._evt("notice", sender,
                                    n.get("title", key), verdict,
                                    detail=(n.get("content", "") or "")[:160],
                                    **extra))
        return events

    # ---------- 考试表 / 任务点 ----------

    def _scan_exams(self, manual=False) -> list[Event]:
        """考试安排：每轮 1 个请求；新考试进事件（首见建基线不报）。

        只留本学期的——考试表混着往年记录（图论/蓝桥杯/上学期期末），
        全放进来用户看到的就是"八年前的考试"列表。"""
        parsed, issues = read_exams(self.client)
        term_start = self._term_start()
        if term_start:
            parsed = [r for r in parsed if r["start"].date() >= term_start]
        self.store.set_exams(parsed, issues)
        if issues or manual:
            return []
        by_key = {f"{r['name']}|{r['start'].strftime('%Y-%m-%d %H:%M')}": r
                  for r in parsed}
        events: list[Event] = []
        for k in self.store.diff_exams(list(by_key.keys())):
            r = by_key.get(k)
            if not r:
                continue
            # title=考试名（时间线主行）；时间串进 detail，别倒挂
            events.append(self._evt(
                "exam", "考试安排", r["name"], classify_exam(r["name"]),
                detail=f"{r['start'].strftime('%m-%d %H:%M')} 开考 · "
                       f"{r['durationMin']}分钟"))
        return events

    def _term_start(self):
        """本学期第 1 周周一（课表锚点）；拿不到返回 None（不过滤兜底）。"""
        try:
            from xuexitong_mcp.client import ms_to_date
            cur = self.store.get_schedule().get("curriculum", {})
            fw = cur.get("firstWeekDate") or cur.get("firstWeekDateReal")
            return ms_to_date(int(fw)) if fw else None
        except Exception:
            return None

    def refresh_progress(self, stop_check=None, courses=None, *, force=False, issues=None) -> bool:
        """任务点总览：逐课查询重（每课 1-2 请求），限速 0.4s/课。

        只在每日全量扫或用户手动刷新时跑；只扫本学期课表内的课
        （往年课不扫不报）。中断（退出程序）时不写缓存——半份数据
        会把"今天已刷"记死，整天不再重试。返回是否完整写入。
        """
        from datetime import datetime as _dt
        if not force and self.store.progress_date == _dt.now().strftime("%Y-%m-%d"):
            return True
        if courses is None:
            courses, issues = read_courses(self.client)
        # 用户规矩：任务点以本学期为主——往年课（马原/高数/上学期网课）
        # 不再扫不再喊"没上完"。课表锚点拿不到时保底全扫
        lessons = self.store.get_schedule().get("lessons", [])
        if lessons:
            courses = selected_courses(courses, lessons=lessons)
        elif active_keys := {k for k, _ in self.store.active_courses()}:
            courses = [c for c in courses if course_key(c) in active_keys]
        if not courses:
            self.store.set_progress([], issues or [issue("课程列表", reason="为空或没有匹配课程")])
            return False
        rows: list[dict] = []
        for co in courses:
            if stop_check and stop_check():
                log.info("任务点总览被中断，丢弃半份数据")
                return False
            rows.append(read_progress(self.client, co))
            time.sleep(0.4)
        self.store.set_progress(rows, issues)
        return not issues and not any(r.get("error") for r in rows)

    def _score_detail(self, c: dict, hw: dict, title: str) -> str:
        """出分事件富化：尽力拉详情页拿"得分 X / 满分 Y"，失败返回空串。"""
        try:
            for it in hw.get("items", []):
                if it.get("title") == title:
                    d = self.client.fetch_homework_detail(c, it["index"])
                    if d.get("score") is not None:
                        full = d.get("full_score")
                        return f"得分 {d['score']}" + \
                            (f" / 满分 {full}" if full else "")
                    break
        except AntispiderError:
            raise
        except Exception as e:
            log.debug("出分详情拉取失败：%s", e)
        return ""

    # ---------- 事件构造 ----------

    def _evt(self, kind: str, course: str, title: str, verdict: dict,
             detail: str = "", **extra) -> Event:
        evt = Event(kind=kind, course=course, title=title, detail=detail,
                    tag=verdict["tag"], priority=verdict["priority"],
                    reason=verdict.get("reason", ""))
        evt.update(extra)
        if self._record_events:   # 往年课全量扫：只建基线，不污染时间线/角标
            self.store.append_timeline(evt)
        return evt

    # ---------- medium 资料的二次确认（可选，由 UI 闲时调用） ----------

    def probe_material(self, c: dict, data_id: int, filename: str) -> bool:
        """下载 pptx 读正文确认是不是作业。返回 True=是作业（升级 high）。"""
        if not self.probe_download:
            return False
        try:
            res = self.client.download_material(c, data_id, probe_dir(), filename)
            hit = material_is_homeworkish(res["path"])
            import os
            os.remove(res["path"])
            return bool(hit)
        except AntispiderError:
            raise
        except Exception as e:
            log.warning("资料预读失败 %s：%s", filename, e)
            return False
