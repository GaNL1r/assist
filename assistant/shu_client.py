"""上大教务只读查询，把已校验的课表和考试交给本地缓存。"""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urlsplit

from assistant.shu import ScheduleError, parse_schedule
from assistant.shu_auth import JWXT, JWXT_URL, SSO, LoginRequired, ShuSession, _REDIRECTS, _location

SCHEDULE_PAGE = JWXT_URL + "/jwglxt/kbcx/xskbcx_cxXskbcxIndex.html?gnmkdm=N2151&layout=default"
_LEGACY_SCHEDULE_PAGE = SCHEDULE_PAGE.replace("cxXskbcxIndex", "cxXskbIndex")
SCHEDULE = JWXT_URL + "/jwglxt/kbcx/xskbcx_cxXsgrkb.html?gnmkdm=N2151"
EXAMS = JWXT_URL + "/jwglxt/kwgl/kscx_cxXsksxxIndex.html"
EXAMS_PAGE = EXAMS + "?gnmkdm=N358105&layout=default"


_TERM_FORMATS = {"xnm": re.compile(r"20[0-9]{2}"), "xqm": re.compile(r"[1-9][0-9]?")}
_TERM_FIELD = r"(?P<field>(?:cx_)?x[nq]m(?:_hide)?)"
_TERM_LITERAL = r"(?P<quote>['\"]?)(?P<value>[0-9]{1,4})(?P=quote)"
_TERM_SCRIPT = (
    re.compile(rf"\b(?:var|let|const)\s+{_TERM_FIELD}\s*=\s*{_TERM_LITERAL}(?=\s*(?:[,;]|$))"),
    re.compile(rf"\$\(\s*['\"]#{_TERM_FIELD}['\"]\s*\)\s*\.val\(\s*{_TERM_LITERAL}\s*\)"),
    re.compile(rf"\bdocument\.getElementById\(\s*['\"]{_TERM_FIELD}['\"]\s*\)\s*\.value"
               rf"\s*=\s*{_TERM_LITERAL}(?=\s*(?:[,;]|$))"),
)


def term_pair(year, term):
    """校验学年起始年份及正方学期代码。"""
    if not _TERM_FORMATS["xnm"].fullmatch(str(year)) or not _TERM_FORMATS["xqm"].fullmatch(str(term)):
        raise ScheduleError("请填写学年起始年份和学期，或都留空使用教务默认学期。")
    return str(year), str(term)


class _TermForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self._select = ""
        self._in_script = False
        self._first = {}
        self._selected = {}
        self._inputs = {}
        self._script_values = {}

    @property
    def defaults(self):
        """读取页面给出的默认值，空选项不退到同一列表中的其他学期。"""
        result = {}
        for field, pattern in _TERM_FORMATS.items():
            first = self._first.get(field, "") if field not in self._selected else ""
            candidates = (self._selected.get(field, ""), self._inputs.get(field + "_hide", ""),
                          self._script_values.get(field, ""), self._inputs.get(field, ""), first)
            result[field] = next((value for value in candidates if pattern.fullmatch(value)), "")
        return result

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in ("select", "input"):
            if tag == "select":
                self._select = ""
            for attr in ("name", "id"):
                field = (values.get(attr) or "").removeprefix("cx_")
                base = field.removesuffix("_hide")
                if base in _TERM_FORMATS:
                    if tag == "select":
                        self._select = base
                    else:
                        self._inputs[field] = (values.get("value") or "").strip()
                    break
        elif tag == "option" and self._select:
            value = (values.get("value") or "").strip()
            if "disabled" not in values:
                self._first.setdefault(self._select, value)
            if "selected" in values:
                self._selected[self._select] = value
        elif tag == "script":
            self._in_script = True
        elif tag == "a" and values.get("href"):
            self.links.append(values["href"])

    def handle_data(self, data):
        if self._in_script:
            for pattern in _TERM_SCRIPT:
                for match in pattern.finditer(data):
                    field = match["field"].removeprefix("cx_").removesuffix("_hide")
                    self._script_values[field] = match["value"]

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = ""
        elif tag == "script":
            self._in_script = False


def _form(body):
    parser = _TermForm()
    try:
        parser.feed(body.decode("utf-8", errors="replace"))
        parser.close()
    except (ValueError, AssertionError):
        raise ScheduleError("教务查询页面格式变了，请稍后再试。") from None
    return parser


class _PageUnavailable(ScheduleError):
    """教务没有提供此查询页面。"""


class _JwxtLogin(LoginRequired):
    def __init__(self, url=""):
        super().__init__("教务需要重新登录。")
        self.url = url


def _exam_text(value):
    if value is None:
        return ""
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or len(value) > 256:
        raise ValueError
    return " ".join(value.split()).replace("<", "＜").replace(">", "＞")


def _exam_time(value, duration):
    """接受正方常见带日期的起止时段，未给时长时保留已知时间。"""
    value = unicodedata.normalize("NFKC", _exam_text(value))
    value = re.sub(r"(\d{4})[年/](\d{1,2})[月/](\d{1,2})日?", r"\1-\2-\3", value)
    date = r"(20\d{2}-\d{1,2}-\d{1,2})"
    clock = r"(\d{1,2}:\d{2})(?::\d{2})?"
    match = re.fullmatch(date + r"[ T(]*" + clock +
                         r"(?:\s*(?:[-~—–]|至|到)\s*(?:" + date + r"[ T]+)?" + clock + r")?\s*\)?", value)
    if not match:
        raise ValueError
    start_date, start_time, end_date, end_time = match.groups()
    start = datetime.strptime(f"{start_date} {start_time}", "%Y-%m-%d %H:%M")
    if end_time:
        end = datetime.strptime(f"{end_date or start_date} {end_time}", "%Y-%m-%d %H:%M")
    elif re.fullmatch(r"\d{1,3}", duration) and int(duration) > 0:
        end = start + timedelta(minutes=int(duration))
    else:
        end = start
    if end < start:
        raise ValueError
    return start.isoformat(), end.isoformat(), str((end - start) // timedelta(minutes=1)) if end > start else ""


def parse_exams(items):
    """只接收白名单字段，考试详情放在独立的教务缓存。"""
    rows = {}
    try:
        if not isinstance(items, list) or len(items) > 1000:
            raise ValueError
        for item in items:
            if not isinstance(item, dict) or not {"kssj", "kcmc"} <= item.keys():
                raise ValueError
            course = _exam_text(item.get("kcmc"))
            when = _exam_text(item.get("kssj"))
            if not course:
                raise ValueError
            if when in ("", "未安排", "待定"):
                continue
            start, end, minutes = _exam_time(when, _exam_text(item.get("kssc")))
            name = _exam_text(item.get("ksmc"))
            rows[course, start] = {"name": course, "examName": name, "start": start, "end": end,
                                   "durationMin": minutes, "source": "教务", "mode": "",
                                   "room": _exam_text(item.get("cdmc")),
                                   "campus": _exam_text(item.get("cdxqmc") or item.get("xqmc")),
                                   "seat": _exam_text(item.get("zwh"))}
    except (TypeError, ValueError, OverflowError):
        raise ScheduleError("教务考试格式变了，请到学校网页查看安排。") from None
    return list(rows.values())


@dataclass(frozen=True)
class ShuResult:
    """已校验的课表预览和考试，单项失败时保留对应旧缓存。"""

    term: tuple[str, str]
    lessons: list[dict] | None
    exams: list[dict] | None
    warnings: tuple[str, ...]
    exam_term: tuple[str, str] | None = None


class ShuClient:
    """教务查询支持会话续期、按学期筛选和有界考试分页。"""

    def __init__(self, session: ShuSession):
        self.session = session

    def _query(self, method, url, **kwargs):
        for _ in range(5):
            response = self.session.request(method, url, **kwargs)
            if response.status in _REDIRECTS:
                target = _location(url, response.location, upgrade_jwxt=True)
                parts = urlsplit(target)
                if parts.hostname == SSO or parts.path == "/sso/shulogin":
                    raise _JwxtLogin(target)
                if "login_slogin" in parts.path:
                    raise _JwxtLogin()
                if parts.hostname == JWXT and method == "GET":
                    url = target
                    continue
                raise ScheduleError("教务查询没有正常返回，请稍后再试。")
            if response.status == 401:
                raise _JwxtLogin()
            if response.status == 403:
                raise ScheduleError("学校拒绝了这次查询，请到教务网页确认访问权限。")
            if response.status == 404:
                raise _PageUnavailable("教务暂时不能查询，请稍后再试。")
            if response.status != 200:
                raise ScheduleError("教务暂时不能查询，请稍后再试。")
            if not response.body.lstrip().startswith((b"{", b"\xef\xbb\xbf{")):
                form = _form(response.body)
                for href in form.links:
                    if href.startswith(("https://" + SSO + "/oauth/authorize",
                                        "https://" + SSO + "/oauth2/authorize")):
                        raise _JwxtLogin(_location(response.url, href))
                text = response.body.lower()
                if ("登录".encode() in text and (b"password" in text or b"login_slogin" in text)
                        or b"/sso/shulogin" in text):
                    raise _JwxtLogin()
            return response
        raise ScheduleError("教务页面跳转次数过多。")

    def _exams(self, year, term):
        rows = []
        count = None
        for page in range(1, 11):
            result = self._query("POST", EXAMS + "?doType=query&gnmkdm=N358105", data={
                "xnm": year, "xqm": term, "_search": "false", "queryModel.showCount": "100",
                "queryModel.currentPage": str(page), "queryModel.sortName": "", "queryModel.sortOrder": "asc",
                "nd": str(int(time.time() * 1000)), "time": str(page - 1)}, headers={"Referer": EXAMS, "X-Requested-With": "XMLHttpRequest"}).json()
            items = result.get("items")
            if not isinstance(items, list) or len(items) > 100:
                break
            def pagination_number(name, default):
                raw = result.get(name, default)
                return int(raw) if re.fullmatch(r"[0-9]{1,5}", str(raw)) else -1

            count = pagination_number("totalCount", len(items)) if count is None else count
            pages = pagination_number("totalPage", max(1, (count + 99) // 100))
            if not 0 <= pages <= 10 or not 0 <= count <= 1000 or ("currentPage" in result and
                    pagination_number("currentPage", -1) != page):
                break
            rows.extend(items)
            if page >= pages:
                if len(rows) == count:
                    return parse_exams(rows)
                break
            if not items:
                break
        raise ScheduleError("教务考试列表没有读完整，请稍后再试。")

    def _read(self, year, term, exams_only):
        selected = (year, term) if year else None
        schedule_term = exam_term = selected
        schedule_pages = (SCHEDULE_PAGE, _LEGACY_SCHEDULE_PAGE)
        defaults_by_page = {}

        def default_term(pages):
            for page in pages:
                if page not in defaults_by_page:
                    defaults_by_page[page] = None
                    try:
                        defaults = _form(self._query("GET", page).body).defaults
                    except _PageUnavailable:
                        continue
                    try:
                        defaults_by_page[page] = term_pair(defaults["xnm"], defaults["xqm"])
                    except ScheduleError:
                        continue
                if defaults_by_page[page]:
                    return defaults_by_page[page]
            raise ScheduleError("没找到教务默认学期，请手动填写学年和学期。")

        lessons, exams, warnings = None, None, []
        if not exams_only:
            try:
                schedule_term = selected or default_term((*schedule_pages, EXAMS_PAGE))
                response = self._query("POST", SCHEDULE, data={"xnm": schedule_term[0], "xqm": schedule_term[1], "kzlx": "ck",
                    "xsdm": "", "kclbdm": "", "kclxdm": ""},
                    headers={"Referer": SCHEDULE, "X-Requested-With": "XMLHttpRequest"})
                if "kbList" not in response.json():
                    raise ScheduleError("教务课表格式变了，请到学校网页查看课表。")
                lessons = parse_schedule(response.body, allow_empty_kb=True)
            except LoginRequired:
                raise
            except ScheduleError as exc:
                warnings.append(str(exc))
        try:
            exam_term = selected or default_term((EXAMS_PAGE, *schedule_pages))
            exams = self._exams(*exam_term)
        except LoginRequired:
            raise
        except ScheduleError as exc:
            warnings.append(str(exc))
        if lessons is None and exams is None:
            raise ScheduleError(" ".join(warnings))
        return ShuResult(schedule_term or exam_term, lessons, exams, tuple(warnings), exam_term=exam_term)

    def sync(self, year="", term="", *, exams_only=False):
        """优先读取已保存的教务会话，过期后尝试一次静默续期。"""
        if year or term:
            year, term = term_pair(year, term)
        self.session.load()
        attempted = False
        while True:
            try:
                result = self._read(year, term, exams_only)
                break
            except LoginRequired as exc:
                if attempted:
                    raise LoginRequired("教务登录还没完成，请稍后重试或清除会话后重新登录。") from None
                attempted = True
                self.session.renew(exc)
            except ScheduleError as exc:
                if self.session.save_error:
                    raise ScheduleError(f"{exc} {self.session.save_error}") from None
                raise
        try:
            self.session.save()
        except ScheduleError as exc:
            result = replace(result, warnings=(*result.warnings, str(exc)))
        return result
