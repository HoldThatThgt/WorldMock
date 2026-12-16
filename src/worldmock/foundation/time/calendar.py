"""@brief 冻结时区内的自然日、钟点与实际秒区间。"""
from datetime import date, datetime, time, timedelta
import logging
import re
from zoneinfo import ZoneInfo
from worldmock.foundation.time.intervals import valid_interval

_LOGGER = logging.getLogger(__name__)
#: 规范 ISO 英文星期缩写（周一至周日，与 date.weekday() 下标一一对应）。
ISO_WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
#: 严格 ASCII 24 小时制 HH:MM 钟点正则（00:00 至 23:59）。
_CLOCK_TIME_RE = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)


def clock_minutes(value: str, *, allow_day_end: bool = False) -> int:
    """@brief 将严格 ASCII HH:MM 钟点串解析为自当地零点起的分钟数。

    @param value 待解析的 HH:MM 钟点字符串
    @param allow_day_end 为真时额外接受 "24:00" 并返回 1440
    @return 自当地零点起算的整数分钟数
    """
    if allow_day_end and value == "24:00":
        return 1440
    if not isinstance(value, str) or _CLOCK_TIME_RE.fullmatch(value) is None:
        _LOGGER.error("Invalid clock time: %r", value)
        bound = "00:00..24:00" if allow_day_end else "00:00..23:59"
        raise ValueError(f"must be HH:MM ({bound})")
    return int(value[:2]) * 60 + int(value[3:])


def clock_window_hours(window: tuple[str, str]) -> tuple[float, float]:
    """@brief 将起止 HH:MM 钟点窗转换为小时浮点二元组（终点允许 24:00）。

    @param window 含起止两个 HH:MM 钟点字符串的二元组
    @return 自当地零点起算的起止小时数二元组
    """
    return (clock_minutes(window[0]) / 60.0, clock_minutes(window[1], allow_day_end=True) / 60.0)


def window_days(window: dict) -> list[date]:
    """@brief 冻结窗口覆盖的本地日期，沿真实本地零点切分。"""
    return [day for day, _, _ in split_local_days(window["start"], window["end"], window["timezone"])]


def local_day_bounds(day: date, timezone: str | ZoneInfo) -> tuple[int, int]:
    """@brief 返回场景本地日的实际整数秒边界，夏令时日不强定为二十四小时。"""
    zone = ZoneInfo(timezone) if isinstance(timezone, str) else timezone
    start = datetime.combine(day, time.min, zone)
    end = datetime.combine(day + timedelta(days=1), time.min, zone)
    return int(start.timestamp()), int(end.timestamp())


def split_local_days(start: int, end: int, timezone: str | ZoneInfo) -> list[tuple[date, int, int]]:
    """@brief 将正时长区间按场景本地零点切分，保留每段真实 epoch 秒。"""
    if not valid_interval(start, end):
        return []
    zone = ZoneInfo(timezone) if isinstance(timezone, str) else timezone
    result = []
    cursor = start
    while cursor < end:
        day = datetime.fromtimestamp(cursor, zone).date()
        _, boundary = local_day_bounds(day, zone)
        stop = min(end, boundary)
        result.append((day, cursor, stop))
        cursor = stop
    return result
