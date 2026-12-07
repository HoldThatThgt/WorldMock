"""分城每日气象物理约束、缺省季节温度门控合成与跨零点连续昼夜温度插值的单元测试。"""

from __future__ import annotations

import hashlib
import math
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from worldmock.exchange_engine.definitions.constants import WEATHER_FACTORS
from worldmock.exchange_engine.weather import (
    DailyWeather,
    check_weather_physics,
    interpolate_temperature_c,
    rounded_temperature_c,
    synthetic_daily_weather,
)


def _epoch(timestamp: str) -> int:
    return int(datetime.fromisoformat(timestamp).timestamp())


def test_check_weather_physics_validates_enum_domain_order_and_snow_bound():
    """合法气象返回 None；错枚举、超域/非有限数、min>max、雪天低温越界均准确返回对应错误类别。"""
    assert check_weather_physics("sunny", 5.0, 15.0) is None
    assert check_weather_physics("snow", 2.0, 2.0) is None
    assert check_weather_physics("snow", -10.5, 4.0) is None

    assert check_weather_physics("storm", 10.0, 20.0) == "condition"
    assert check_weather_physics("sunny", 10.0, 9.9) == "order"
    assert check_weather_physics("snow", 2.01, 5.0) == "snow"

    for bad_val in (True, False, float("nan"), float("inf"), float("-inf"), -60.1, 55.1):
        assert check_weather_physics("sunny", bad_val, 10.0) == "range"
        assert check_weather_physics("sunny", 10.0, bad_val) == "range"


def test_synthetic_daily_weather_is_deterministic_seasonal_and_per_city():
    """未配置气象时的合成对同种子同城同日确定可复现，七月不出雪，各城在同种子同日相互独立且均满足物理约束。"""
    root_a = hashlib.sha256(b"random:7").hexdigest()
    root_b = hashlib.sha256(b"random:7").hexdigest()
    assert synthetic_daily_weather(root_a, "test-city", "2026-01-05") == synthetic_daily_weather(
        root_b, "test-city", "2026-01-05")

    july_conditions = set()
    jan_snow_temps = []
    for seed in range(600):
        root = hashlib.sha256(f"random:{seed}".encode()).hexdigest()
        july = synthetic_daily_weather(root, "test-city", "2026-07-15")
        assert july.condition in WEATHER_FACTORS
        assert check_weather_physics(july.condition, july.min_temp_c, july.max_temp_c) is None
        july_conditions.add(july.condition)

        jan = synthetic_daily_weather(root, "test-city", "2026-01-15")
        assert check_weather_physics(jan.condition, jan.min_temp_c, jan.max_temp_c) is None
        if jan.condition == "snow":
            jan_snow_temps.append((jan.min_temp_c, jan.max_temp_c))
    assert "snow" not in july_conditions
    assert jan_snow_temps and all(low <= 2.0 for low, _ in jan_snow_temps)

    # 同一天各种子下的多城结果相互独立，至少存在不同值。
    diff_pairs = [
        seed for seed in range(30)
        for root in (hashlib.sha256(f"random:{seed}".encode()).hexdigest(),)
        for a, b in ((
            synthetic_daily_weather(root, "test-city", "2026-01-05"),
            synthetic_daily_weather(root, "city-b", "2026-01-05"),
        ),)
        if (a.condition, a.min_temp_c, a.max_temp_c) != (b.condition, b.min_temp_c, b.max_temp_c)
    ]
    assert diff_pairs


def test_interpolate_temperature_anchors_continuity_and_cross_midnight_boundaries():
    """05:00/15:00 精准锚定日极值，零点两侧连续无跳变，[00:00,05:00) 只读前日峰值，[15:00,24:00) 只读次日谷值。"""
    table = {
        "2026-01-04": DailyWeather("test-city", "2026-01-04", "sunny", 0.0, 20.0),
        "2026-01-05": DailyWeather("test-city", "2026-01-05", "cloudy", 2.0, 12.0),
        "2026-01-06": DailyWeather("test-city", "2026-01-06", "sunny", -4.0, 14.0),
    }
    lookup = table.__getitem__
    tz = "Asia/Shanghai"

    assert interpolate_temperature_c(_epoch("2026-01-05T05:00:00+08:00"), tz, lookup) == pytest.approx(2.0)
    assert interpolate_temperature_c(_epoch("2026-01-05T15:00:00+08:00"), tz, lookup) == pytest.approx(12.0)
    # 05:00 -> 15:00 中点 10:00 为上下极值均值。
    assert interpolate_temperature_c(_epoch("2026-01-05T10:00:00+08:00"), tz, lookup) == pytest.approx(7.0)

    # 零点连续：2026-01-04T23:59:59 与 2026-01-05T00:00:00 无阶跃。
    before_mid = interpolate_temperature_c(_epoch("2026-01-04T23:59:59+08:00"), tz, lookup)
    at_mid = interpolate_temperature_c(_epoch("2026-01-05T00:00:00+08:00"), tz, lookup)
    assert abs(at_mid - before_mid) < 0.005

    # 修改当日 max_temp_c 不影响 [00:00, 05:00)；修改当日 min_temp_c 不影响 (15:00, 24:00)。
    alt_today_max = {**table, "2026-01-05": DailyWeather("test-city", "2026-01-05", "cloudy", 2.0, 35.0)}
    assert interpolate_temperature_c(_epoch("2026-01-05T02:00:00+08:00"), tz, lookup) == pytest.approx(
        interpolate_temperature_c(_epoch("2026-01-05T02:00:00+08:00"), tz, alt_today_max.__getitem__))

    alt_today_min = {**table, "2026-01-05": DailyWeather("test-city", "2026-01-05", "cloudy", -10.0, 12.0)}
    assert interpolate_temperature_c(_epoch("2026-01-05T20:00:00+08:00"), tz, lookup) == pytest.approx(
        interpolate_temperature_c(_epoch("2026-01-05T20:00:00+08:00"), tz, alt_today_min.__getitem__))

    # 夏令时切换日（America/New_York 春跳 2026-03-08T02:00->03:00）锚点仍单调。
    ny_table = {
        "2026-03-07": DailyWeather("ny", "2026-03-07", "sunny", 4.0, 16.0),
        "2026-03-08": DailyWeather("ny", "2026-03-08", "sunny", 6.0, 18.0),
        "2026-03-09": DailyWeather("ny", "2026-03-09", "sunny", 5.0, 17.0),
    }
    t_ny = int(datetime(2026, 3, 8, 4, 0, tzinfo=ZoneInfo("America/New_York")).timestamp())
    assert 6.0 <= interpolate_temperature_c(t_ny, "America/New_York", ny_table.__getitem__) <= 16.0


def test_rounded_temperature_uses_floor_half_up_for_positive_and_negative_halves():
    """正负半整数摄氏度均严格采用 floor(T + 0.5) 进位而非银行家舍入。"""
    tz = "Asia/Shanghai"
    pos = {
        "2026-01-04": DailyWeather("c", "2026-01-04", "sunny", 0.0, 5.0),
        "2026-01-05": DailyWeather("c", "2026-01-05", "sunny", 0.0, 5.0),
    }
    neg = {
        "2026-01-04": DailyWeather("c", "2026-01-04", "sunny", -5.0, 0.0),
        "2026-01-05": DailyWeather("c", "2026-01-05", "sunny", -5.0, 0.0),
    }
    ten_am = _epoch("2026-01-05T10:00:00+08:00")
    assert interpolate_temperature_c(ten_am, tz, pos.__getitem__) == pytest.approx(2.5)
    assert rounded_temperature_c(ten_am, tz, pos.__getitem__) == math.floor(2.5 + 0.5) == 3
    assert interpolate_temperature_c(ten_am, tz, neg.__getitem__) == pytest.approx(-2.5)
    assert rounded_temperature_c(ten_am, tz, neg.__getitem__) == math.floor(-2.5 + 0.5) == -2
