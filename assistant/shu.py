"""上海大学个人课表解析及教学周配置。"""

import csv
import hashlib
import io
import json
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone

from xuexitong_mcp.client import compress_weeks, expand_weeks

# 上海大学本科生院「上课时间」 https://bksy.shu.edu.cn/index/jsfw1/rcjxgz/sksj.htm
SECTION_TIMES = (
    "08:00-08:45", "08:55-09:40", "10:00-10:45", "10:55-11:40",
    "13:00-13:45", "13:55-14:40", "15:00-15:45", "15:55-16:40",
    "18:00-18:45", "18:55-19:40", "20:00-20:45", "20:55-21:40",
)
MAX_BYTES = 2 * 1024 * 1024
MAX_WEEKS = 52


class ScheduleError(ValueError):
    """可显示给用户的错误，不能含有服务端返回文本或课程数据。"""


def _normalize(value) -> str:
    text = unicodedata.normalize("NFKC", str(value))
    return re.sub(r"\s+", "", text).translate(str.maketrans("、—–至~", ",----"))


def parse_weeks(value) -> set[int]:
    """周/单双周修饰紧邻的一组范围，如 1-6,9-12周(单),14周。"""
    result, group = set(), set()
    text = _normalize(value)
    if len(text) > 512:
        raise ScheduleError("周次过长")
    for part in text.split(","):
        match = re.fullmatch(r"第?(\d{1,2})(?:-(\d{1,2}))?(周?)(?:\(([单双奇偶])周?\)|([单双奇偶])周?)?", part)
        if not match:
            raise ScheduleError("周次格式无法识别")
        low, high, suffix, paren, plain = match.groups()
        start, end = int(low), int(high or low)
        if not 1 <= start <= end <= MAX_WEEKS:
            raise ScheduleError("周次超出范围")
        group.update(range(start, end + 1))
        parity = paren or plain
        if parity:
            group = {w for w in group if w % 2 == int(parity in "单奇")}
            if not group:
                raise ScheduleError("周次与单双周冲突")
        if suffix or parity:
            result.update(group)
            group.clear()
    return result | group


def _text(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 256:
        raise ScheduleError("课程文字格式异常")
    # 不把外部内容当作 QML 富文本或日历换行。
    return " ".join(value.split()).replace("<", "＜").replace(">", "＞")


def _lesson_key(row: dict) -> tuple:
    name = _text(row.get("kcmc"))
    if not name:
        raise ScheduleError("缺少课程名称")
    day = _normalize(row.get("weekday_num") or row.get("xqj") or row.get("weekday") or row.get("xqjmc"))
    day = re.sub(r"^(星期|周)", "", day).translate(str.maketrans("一二三四五六日天", "12345677"))
    if not re.fullmatch("[1-7]", day):
        raise ScheduleError("星期无法识别")
    period = _normalize(row.get("period_simple") or row.get("jcs") or row.get("period") or row.get("jc"))
    match = re.fullmatch(r"第?(\d{1,2})(?:-(\d{1,2}))?节?", period)
    if not match:
        raise ScheduleError("节次无法识别")
    begin, end = int(match[1]), int(match[2] or match[1])
    if not 1 <= begin <= end <= len(SECTION_TIMES):
        raise ScheduleError("节次超出上大本科作息表范围")
    return (name, int(day), begin, end - begin + 1, _text(row.get("room") or row.get("cdmc")),
            _text(row.get("teacher") or row.get("xm")))


def _csv_rows(text: str) -> list[dict]:
    fields = {"课程名称": "kcmc", "星期": "weekday_num", "节次": "period_simple",
              "周次": "weeks", "教室": "room", "教师": "teacher"}
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    if not {"课程名称", "星期", "节次", "周次"}.issubset(reader.fieldnames or ()):
        raise ScheduleError("CSV 需要课程名称、星期、节次和周次四列。")
    rows = []
    for row in reader:
        if None in row or len(rows) >= 1000:
            raise ScheduleError("CSV 行列数异常，含英文逗号的字段请用双引号包裹。")
        rows.append({key: row.get(label) for label, key in fields.items()})
    return rows


def parse_schedule(raw: bytes, *, from_csv: bool = False, allow_empty_kb: bool = False) -> list[dict]:
    """整份校验，避免将部分失败误作课程减少。丢弃学号、教学班号等无关字段。"""
    if len(raw) > MAX_BYTES:
        raise ScheduleError("文件超过 2 MB，请只导入个人课表。")
    try:
        text = raw.decode("utf-8-sig")
        data = {"courses": _csv_rows(text)} if from_csv else json.loads(text)
    except ScheduleError:
        raise
    except (ValueError, RecursionError, csv.Error):
        raise ScheduleError("无法解析课表，请检查文件格式和 UTF-8 编码。") from None
    if not isinstance(data, dict):
        raise ScheduleError("请使用含 courses 或 kbList 的个人课表。")
    if data.get("success", True) is not True:
        raise ScheduleError("课表读取失败，请在来源端确认学校 VPN、登录状态和学期后重试。")
    rows = data.get("courses", data.get("kbList"))
    if not isinstance(rows, list) or (not rows and not (allow_empty_kb and "courses" not in data)):
        raise ScheduleError("没有可导入的课表，请检查学期和文件内容。")
    if len(rows) > 1000 or ("courses" in data and data.get("count", len(rows)) != len(rows)):
        raise ScheduleError("课表条数异常，请重新获取完整课表。")
    merged = {}
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ScheduleError(f"第 {i} 条记录无效。")
        try:
            key = _lesson_key(row)
            merged.setdefault(key, set()).update(parse_weeks(row.get("weeks") or row.get("zcd")))
        except ScheduleError as exc:
            raise ScheduleError(f"第 {i} 条记录的{exc}。") from None
    return [{"name": name, "dayOfWeek": day, "beginNumber": begin, "length": length,
             "location": room, "teacherName": teacher, "weeks": compress_weeks(weeks)}
            for (name, day, begin, length, room, teacher), weeks in merged.items()]


def make_schedule(lessons: list[dict], first: str, weeks: int) -> dict:
    """首周周一由用户按教学校历确认。不要从选课学期猜教学日期。"""
    try:
        monday = date.fromisoformat(first)
        if monday.isoformat() != first or monday.weekday() != 0 or not 2000 <= monday.year <= 2099:
            raise ValueError
    except ValueError:
        raise ScheduleError("请按 YYYY-MM-DD 填写本张课表第 1 周的周一。") from None
    if not lessons or not 1 <= weeks <= MAX_WEEKS:
        raise ScheduleError("请检查课程和学期周数。")
    if any(max(expand_weeks(row["weeks"])) > weeks for row in lessons):
        raise ScheduleError("课表中有课程超出所填的学期周数。")
    stamp = datetime.combine(monday, time.min, timezone(timedelta(hours=8)))
    result = []
    for row in lessons:
        # 日历 UID 在重导入时保持稳定，不同天同一节次不能互相覆盖。
        identity = [first, row["name"], row["dayOfWeek"], row["beginNumber"], row["length"],
                    row["location"], row["teacherName"]]
        digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
        result.append(dict(row, lessonId="shu-" + digest))
    return {"source": "shu", "first": first,
            "last": (monday + timedelta(weeks=weeks, days=-1)).isoformat(),
            "curriculum": {"firstWeekDate": int(stamp.timestamp() * 1000), "maxWeek": weeks,
                           "lessonTimeConfigArray": list(SECTION_TIMES)},
            "lessons": result}
