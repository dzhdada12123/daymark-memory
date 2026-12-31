"""Conservative UTC time constraints for a host-approved Chinese fact question."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from . import instant

_PRIOR = {"大前天": 3, "前天": 2, "昨天": 1, "昨日": 1, "昨儿": 1, "昨儿个": 1}
_DAY = re.compile(r"大前天|前天|昨天|昨日|昨儿个?|(?<!\d)\d{4}-\d\d-\d\d(?!\d)")
_CURRENT = re.compile(r"现在|此时|此刻|当下|当前|今天|今日|眼下")
_COMPARE = re.compile(
    r"比较|对比(?!表|图)|相比|分别|各[是用选自为]|(?:昨天|昨日|前天|昨儿个?)呢|"
    r"比呢|有(?:什么)?(?:差|区别)|一样吗|相同吗|同一.{0,12}吗"
)
_DENY = re.compile(
    r"取消|作废|(?:不用|不要|不必|不许|不允许|无需|禁止|勿|(?<![分区差])别|不(?:再|做|需要|想|准|能)?)"
    r"[^，。！？；\n]{0,5}(?:对比|比较|看|查|调|翻|读|提取|历史|旧值|过去|昨天|昨日|前天)|"
    r"(?:只|仅)(?:要|需|用|看|查|报|给|说|返回).{0,8}(?:当前|现在|今天|现值|此刻|最新)"
)
_THEN = re.compile(
    r"(?:当时|那时|那天|彼时|彼刻).{0,6}(?:知道|已知|知晓|掌握|获知|了解|收到|得知|记录在案)"
)
_REVIEW = re.compile(r"回看|回溯|追溯|回顾|回头看")
_UNCLEAR = re.compile(
    r"明天|明日|后天|上周|上个月|去年|\d+天前|\d+月|\d+日|时区|当地|本地时间|"
    r"(?:北京|上海|纽约|美东|美西|中部|东部|西部|太平洋|伦敦|东京)时间|夏令时|标准时|"
    r"UTC\s*[+\-−]|[A-Z]{2,5}T(?![A-Z])|[AP]M(?![A-Z])|昨天到|昨天至|凌晨前|左右|大约",
    re.I,
)
_PART = r"凌晨|清晨|早上|上午|中午|下午|傍晚|晚上|夜里"
_TIME = re.compile(
    rf"\s*(?:的\s*)?(?:UTC\s*)?(?P<part>{_PART})?\s*"
    r"(?P<hour>\d{1,2}|[零一二两三四五六七八九十]{1,3})"
    r"(?:[:：](?P<minute>\d\d)|[点时](?:(?P<half>半)|(?P<min>\d{1,2})分)?)",
    re.I,
)
# A time we cannot resolve must not silently become midnight.
_CLOCK_HINT = re.compile(
    rf"{_PART}|\d\s*[:：]|[\d零一二两三四五六七八九十]\s*[时点]|黄昏|午夜|深夜|白天|今晚|昨晚"
)
_DIGITS = "零一二三四五六七八九"


def _hour(value):
    if value.isdecimal():
        return int(value)
    value = value.replace("两", "二")
    if len(value) == 1 and value != "十":
        return _DIGITS.index(value)
    left, right = value.split("十")
    if left not in ("", "一", "二") or len(right) > 1:
        raise ValueError("invalid hour")
    return (_DIGITS.index(left) if left else 1) * 10 + (_DIGITS.index(right) if right else 0)


def _target(question, matches, today):
    """Accept one distinct day, with at most one attached wall clock."""
    day = matches[0].group()
    if any(m.group() != day for m in matches):
        return None
    target_day = today - timedelta(days=_PRIOR[day]) if day in _PRIOR else date.fromisoformat(day)
    if target_day >= today:
        return None
    clocks = [t for m in matches if (t := _TIME.match(question, m.end()))]
    if len(clocks) > 1:
        return None
    hour = minute = 0
    remaining = question
    if clocks:
        c = clocks[0]
        remaining = question[: c.start()] + " " + question[c.end() :]
        if re.match(r"[:：+−\d秒分半-]|[一二三四五六七八九十]+分", question[c.end() :]):
            return None
        hour = _hour(c["hour"])
        minute = int(c["minute"] or c["min"] or (30 if c["half"] else 0))
        if c["part"]:
            if hour > 12:
                return None
            if c["part"] in ("下午", "傍晚", "晚上", "夜里"):
                if not 1 <= hour < 12:
                    return None
                hour += 12
            elif c["part"] == "中午" and hour != 12:
                return None
            elif hour == 12 and c["part"] != "中午":
                return None
    if _CLOCK_HINT.search(remaining):
        return None
    return datetime(target_day.year, target_day.month, target_day.day, hour, minute, tzinfo=UTC)


@dataclass(frozen=True)
class FactTime:
    """A single requested view, or a second point for the existing paired read."""

    compare_at: str | None = None
    effective: datetime | None = None
    as_known: bool = False
    current_only: bool = False

    def constrain(self, args, supplied):
        if self.current_only and supplied:
            raise PermissionError("history was declined")
        if self.effective is None:
            return
        point = self.effective.isoformat().replace("+00:00", "Z")
        # Never remove or move a caller's knowledge limit forward. In a retrospective
        # view fill missing effective time only. A historical view also caps lookahead.
        if "as_of" not in supplied or (self.as_known and supplied["as_of"] > self.effective):
            args["as_of"] = point
        if self.as_known and ("known_at" not in supplied or supplied["known_at"] > self.effective):
            args["known_at"] = point


def resolve(question, clock):
    """Select a limited time intent from a standalone question, never from tool text."""
    if _DENY.search(question):
        return FactTime(current_only=True)
    if _UNCLEAR.search(question):
        return FactTime()
    question = question.replace("昨晚", "昨天晚上")
    matches = list(_DAY.finditer(question))
    if not matches:
        return FactTime()
    known = bool(_THEN.search(question))
    review = bool(_REVIEW.search(question))
    compare = bool(_CURRENT.search(question) and _COMPARE.search(question))
    if sum((known, review, compare)) != 1:
        return FactTime()
    now = clock()
    instant(now)
    try:
        at = _target(question, matches, now.astimezone(UTC).date())
    except (ValueError, OverflowError):
        return FactTime()
    if at is None:
        return FactTime()
    if compare:
        if re.search("已知|知道|知晓|当时|掌握|不重要", question):
            return FactTime()
        return FactTime(compare_at=at.isoformat().replace("+00:00", "Z"))
    return FactTime(effective=at, as_known=known)
