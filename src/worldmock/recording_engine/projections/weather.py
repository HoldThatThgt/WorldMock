"""@brief 从冻结运行或导出素材投影并双向认证全城扩窗气象表 weather.jsonl。"""

from __future__ import annotations

import hashlib
import logging
import tomllib
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from worldmock.exchange_engine.definitions.constants import WEATHER_FACTORS, WEATHER_LABELS
from worldmock.exchange_engine.weather import DailyWeather, check_weather_physics, synthetic_daily_weather
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.validation.frozen_environment import frozen_inputs
from worldmock.resource_engine.catalog.loader import parse_catalog_lines
from worldmock.resource_engine.catalog.models import Location, WeatherRow

_LOGGER = logging.getLogger(__name__)
#: 正式导出 weather.jsonl 每行的闭合七字段集合。
WEATHER_ARTIFACT_FIELDS = frozenset({
    "city_id", "local_date", "condition", "weather_label", "speed_factor", "min_temp_c", "max_temp_c",
})


def _expanded_days(daily_coverage: list[str]) -> tuple[str, ...]:
    """@brief 按覆盖首末本地日各自外扩一天生成连续升序日期元组。"""
    if not daily_coverage:
        _LOGGER.error("Weather export requires non-empty daily_coverage")
        raise IntegrityError("Export weather facts require non-empty daily_coverage")
    start = date.fromisoformat(daily_coverage[0]) - timedelta(days=1)
    end = date.fromisoformat(daily_coverage[-1]) + timedelta(days=1)
    return tuple((start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1))


def _weather_record(daily: DailyWeather) -> dict[str, Any]:
    """@brief 将单条每日气象转换为带中文标签与速度系数的导出字典。"""
    return {
        "city_id": daily.city_id,
        "local_date": daily.local_date,
        "condition": daily.condition,
        "weather_label": WEATHER_LABELS[daily.condition],
        "speed_factor": WEATHER_FACTORS[daily.condition],
        "min_temp_c": daily.min_temp_c,
        "max_temp_c": daily.max_temp_c,
    }


def _declared_rows(raw_weather: bytes, cities: list[str], days: tuple[str, ...]) -> list[dict[str, Any]]:
    """@brief 从冻结目录 weather.jsonl 校验并切出全城扩窗记录。"""
    parsed = parse_catalog_lines(raw_weather, "weather.jsonl", WeatherRow)
    by_key = {(row.city_id, row.local_date): row for row in parsed}
    if len(by_key) != len(parsed):
        _LOGGER.error("Frozen weather.jsonl contains duplicate (city_id, local_date) rows")
        raise IntegrityError("Export weather facts disagree with frozen environment")
    records: list[dict[str, Any]] = []
    for city_id in cities:
        for day in days:
            row = by_key.get((city_id, day))
            if row is None or check_weather_physics(row.condition, row.min_temp_c, row.max_temp_c) is not None:
                _LOGGER.error("Frozen weather.jsonl lacks valid entry for (%s, %s)", city_id, day)
                raise IntegrityError("Export weather facts disagree with frozen environment")
            records.append(_weather_record(DailyWeather(
                row.city_id, row.local_date, row.condition, row.min_temp_c, row.max_temp_c)))
    return records


def _synthetic_rows(raw_config: bytes, cities: list[str], days: tuple[str, ...]) -> list[dict[str, Any]]:
    """@brief 未配置 weather.jsonl 时，从冻结配置种子的确定性合成规则生成全城扩窗记录。"""
    try:
        config = tomllib.loads(raw_config.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        _LOGGER.error("Frozen config.toml could not be decoded for weather projection: %s", error)
        raise IntegrityError("Export weather facts disagree with frozen environment") from error
    seed = config.get("seed")
    if type(seed) is not int:
        _LOGGER.error("Frozen config.toml seed is invalid for weather projection")
        raise IntegrityError("Export weather facts disagree with frozen environment")
    random_root = hashlib.sha256(f"random:{seed}".encode()).hexdigest()
    return [_weather_record(synthetic_daily_weather(random_root, city_id, day)) for city_id in cities for day in days]


def project_frozen_weather(root: Path, frozen: dict[str, Any], daily_coverage: list[str]) -> list[dict[str, Any]]:
    """@brief 从运行目录或导出目录的冻结素材按 (city_id, local_date) 升序投影全城扩窗气象表。"""
    inputs, _ = frozen_inputs(root, frozen["environment_assets"])
    locations = parse_catalog_lines(inputs["catalog/location.jsonl"], "location.jsonl", Location)
    cities = sorted({row.city_id for row in locations})
    days = _expanded_days(daily_coverage)
    raw_weather = inputs.get("catalog/weather.jsonl", b"")
    if raw_weather:
        return _declared_rows(raw_weather, cities, days)
    return _synthetic_rows(inputs["config.toml"], cities, days)


def validate_weather_events(weather_rows: list[dict[str, Any]], events: list[dict[str, Any]]) -> None:
    """@brief 核对导出气象行闭合字段与物理约束，并确认 events.jsonl 中每条午夜天气事件与之完全一致。"""
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for row in weather_rows:
        if set(row) != WEATHER_ARTIFACT_FIELDS:
            _LOGGER.error("Exported weather row fields disagree with closed schema")
            raise IntegrityError("Export weather facts disagree with frozen environment")
        cond = row["condition"]
        if (check_weather_physics(cond, row["min_temp_c"], row["max_temp_c"]) is not None
                or row["weather_label"] != WEATHER_LABELS[cond] or row["speed_factor"] != WEATHER_FACTORS[cond]):
            _LOGGER.error("Exported weather row violates weather physics or labels")
            raise IntegrityError("Export weather facts disagree with frozen environment")
        by_key[(row["city_id"], row["local_date"])] = row
    for event in events:
        if event.get("event_type") != "environment_event" or event["data"].get("kind") != "weather":
            continue
        data = event["data"]
        row = by_key.get((data["city_id"], data["local_date"]))
        if row is None or any(row[k] != data[k] for k in ("condition", "speed_factor", "min_temp_c", "max_temp_c")):
            _LOGGER.error("Weather event for (%s, %s) disagrees with exported weather.jsonl",
                          data.get("city_id"), data.get("local_date"))
            raise IntegrityError("Export weather events disagree with exported weather")
