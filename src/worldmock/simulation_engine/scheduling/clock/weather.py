"""@brief 从冻结目录读取分城每日天气并按跨零点分段半余弦求值整数摄氏气温。"""

from worldmock.exchange_engine.definitions.constants import WEATHER_FACTORS, WEATHER_LABELS
from worldmock.exchange_engine.weather import rounded_temperature_c
from worldmock.foundation.time.readable import local_date


def local_weather_date(state) -> str:
    """@brief 当前绝对时刻换算为运行时区日期。"""
    return local_date(state.current_time, state.timezone)


def current_weather(catalog, state, city_id: str) -> str:
    """@brief 按冻结目录读取指定城市当前本地日期的天气枚举。"""
    return catalog.daily_weather(city_id, local_weather_date(state)).condition


def current_temperature_c(catalog, state, city_id: str) -> int:
    """@brief 按冻结目录与跨零点分段半余弦曲线计算指定城市当前时刻的整数摄氏气温。"""
    return rounded_temperature_c(
        state.current_time, state.timezone, lambda day: catalog.daily_weather(city_id, day))


def city_weather_factor(catalog, state, city_id: str) -> float:
    """@brief 报价和同城业务读取指定城市实际天气系数。"""
    return WEATHER_FACTORS[current_weather(catalog, state, city_id)]


def trip_weather_factor(catalog, state, origin_city: str, destination_city: str) -> float:
    """@brief 所有出行统一按起终点所在城市天气系数较小值冻结天气系数。"""
    return min(city_weather_factor(catalog, state, origin_city), city_weather_factor(catalog, state, destination_city))
