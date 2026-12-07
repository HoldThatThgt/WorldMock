"""@brief 分城每日气象物理校验、缺省季节温度门控合成与跨零点连续昼夜温度插值。"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from worldmock.exchange_engine.definitions.constants import (
    SNOW_MAX_MIN_TEMP_C,
    TEMPERATURE_MAX_HOUR_LOCAL,
    TEMPERATURE_MIN_HOUR_LOCAL,
    WEATHER_FACTORS,
    WEATHER_MAX_TEMP_C,
    WEATHER_MIN_TEMP_C,
)
from worldmock.foundation.randomness import random_stream

#: 缺省合成每日气象时各天气条件对应的日较差（℃）。
_SYNTHETIC_DIURNAL_SPAN = {"sunny": 10.0, "cloudy": 7.0, "light_rain": 5.0, "heavy_rain": 4.0, "snow": 5.0}
_COLD_CUTOFFS = (("sunny", 0.35), ("cloudy", 0.70), ("light_rain", 0.80), ("snow", 1.0))
_WARM_CUTOFFS = (("sunny", 0.40), ("cloudy", 0.72), ("light_rain", 0.92), ("heavy_rain", 1.0))


@dataclass(frozen=True, slots=True)
class DailyWeather:
    """@brief 单座城市单个本地日期的天气枚举与日最低、最高摄氏温度包络。"""

    #: 城市唯一标识。
    city_id: str
    #: 规范 ISO 本地日期（YYYY-MM-DD）。
    local_date: str
    #: 五类天气条件枚举之一。
    condition: str
    #: 当日最低摄氏温度（℃）。
    min_temp_c: int | float
    #: 当日最高摄氏温度（℃）。
    max_temp_c: int | float


def is_finite_temperature(value: object) -> bool:
    """@brief 核验温度为严格有限数字（拒绝布尔、NaN 与无穷）。"""
    return type(value) in (int, float) and math.isfinite(value)


def check_weather_physics(condition: str, min_temp_c: object, max_temp_c: object) -> str | None:
    """@brief 核验天气枚举与日极值温度满足地球物理域、高低序及雪天低温约束，正常返回 None。"""
    if condition not in WEATHER_FACTORS:
        return "condition"
    if not is_finite_temperature(min_temp_c) or not is_finite_temperature(max_temp_c):
        return "range"
    if not WEATHER_MIN_TEMP_C <= min_temp_c <= WEATHER_MAX_TEMP_C:
        return "range"
    if not WEATHER_MIN_TEMP_C <= max_temp_c <= WEATHER_MAX_TEMP_C:
        return "range"
    if min_temp_c > max_temp_c:
        return "order"
    if condition == "snow" and min_temp_c > SNOW_MAX_MIN_TEMP_C:
        return "snow"
    return None


def synthetic_daily_weather(random_root: str, city_id: str, local_date: str) -> DailyWeather:
    """@brief 未配置 weather.jsonl 时，按季节余弦、分城常驻温差与温度门控确定性合成当日气象。"""
    year_day = date.fromisoformat(local_date).timetuple().tm_yday
    season = 15.0 - 13.0 * math.cos(2.0 * math.pi * (year_day - 20) / 365.0)
    city_offset = random_stream(random_root, f"weather-city:{city_id}").uniform(-6.0, 6.0)
    stream = random_stream(random_root, f"weather:{city_id}:{local_date}")
    mean_temp = season + city_offset + stream.uniform(-3.0, 3.0)
    roll = stream.random()
    cutoffs = _COLD_CUTOFFS if mean_temp <= 4.5 else _WARM_CUTOFFS
    condition = next((name for name, limit in cutoffs if roll < limit), cutoffs[-1][0])
    half_span = _SYNTHETIC_DIURNAL_SPAN[condition] / 2.0
    low = round(max(WEATHER_MIN_TEMP_C, mean_temp - half_span), 1)
    high = round(min(WEATHER_MAX_TEMP_C, max(low, mean_temp + half_span)), 1)
    return DailyWeather(city_id=city_id, local_date=local_date, condition=condition, min_temp_c=low, max_temp_c=high)


def _anchor_epoch(day: date, hour: int, zone: ZoneInfo) -> int:
    """@brief 将本地整点锚点换算为唯一 UTC 纪元秒，跨夏令时仍保持单调顺序。"""
    return int(datetime.combine(day, time(hour, 0), zone).timestamp())


def interpolate_temperature_c(moment_epoch: int, timezone: str, lookup: Callable[[str], DailyWeather]) -> float:
    """@brief 在本地 05:00 谷值与 15:00 峰值之间执行跨零点连续分段半余弦插值，返回连续摄氏度。"""
    zone = ZoneInfo(timezone)
    today = datetime.fromtimestamp(moment_epoch, zone).date()
    t_min_today = _anchor_epoch(today, TEMPERATURE_MIN_HOUR_LOCAL, zone)
    t_max_today = _anchor_epoch(today, TEMPERATURE_MAX_HOUR_LOCAL, zone)
    today_weather = lookup(today.isoformat())
    if moment_epoch < t_min_today:
        prev_day = today - timedelta(days=1)
        t0 = _anchor_epoch(prev_day, TEMPERATURE_MAX_HOUR_LOCAL, zone)
        temp0 = float(lookup(prev_day.isoformat()).max_temp_c)
        t1, temp1 = t_min_today, float(today_weather.min_temp_c)
    elif moment_epoch <= t_max_today:
        t0, temp0 = t_min_today, float(today_weather.min_temp_c)
        t1, temp1 = t_max_today, float(today_weather.max_temp_c)
    else:
        next_day = today + timedelta(days=1)
        t0, temp0 = t_max_today, float(today_weather.max_temp_c)
        t1 = _anchor_epoch(next_day, TEMPERATURE_MIN_HOUR_LOCAL, zone)
        temp1 = float(lookup(next_day.isoformat()).min_temp_c)
    ratio = min(1.0, max(0.0, (moment_epoch - t0) / (t1 - t0)))
    return (temp0 + temp1) / 2.0 - ((temp1 - temp0) / 2.0) * math.cos(math.pi * ratio)


def rounded_temperature_c(moment_epoch: int, timezone: str, lookup: Callable[[str], DailyWeather]) -> int:
    """@brief 按标准四舍五入进位规则（floor(T + 0.5)）返回整数摄氏气温。"""
    return math.floor(interpolate_temperature_c(moment_epoch, timezone, lookup) + 0.5)
