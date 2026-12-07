"""weather.jsonl 可选全有全无装入、物理准入、多城覆盖校核与窗口扩一天校验测试。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
import tomlkit

from tests.frozen_inputs import fixture_metadata
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from worldmock.configuration.inputs.environment import load_environment
from worldmock.exchange_engine.weather import synthetic_daily_weather
from worldmock.resource_engine.catalog.identity import refresh_manifest_identity
from worldmock.resource_engine.catalog.loader import validate_catalog_files
from worldmock.resource_engine.registration.errors import RegistrationError


def _weather_rows(cities: list[str], start: str, end: str, *, condition: str = "sunny",
                  min_t: float = 4.0, max_t: float = 14.0) -> list[dict]:
    """按 (city_id, local_date) 升序生成闭合 5 字段气象记录。"""
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    days = [(s + timedelta(days=i)).isoformat() for i in range((e - s).days + 1)]
    return [
        {
            "city_id": cid,
            "local_date": day,
            "condition": condition,
            "min_temp_c": min_t,
            "max_temp_c": max_t,
        }
        for cid in sorted(cities)
        for day in days
    ]


def _add_city_b(root: Path) -> None:
    locs = catalog_rows(root, "location.jsonl")
    locs.append({"app_ids": [], "city_id": "city-b", "kind": "park", "location_id": "hub-b", "name": "乙城站"})
    write_catalog_rows(root, "location.jsonl", sorted(locs, key=lambda r: r["location_id"]))
    methods = catalog_rows(root, "travel-method.jsonl")
    methods.append({
        "city_wide": False, "exertion": "light", "name": "高铁",
        "price_per_km_fen": 0, "speed_meters_per_second": 50,
        "start_price_fen": 1000, "travel_method_id": "hsr",
    })
    write_catalog_rows(root, "travel-method.jsonl", sorted(methods, key=lambda r: r["travel_method_id"]))
    apps = catalog_rows(root, "app-catalog.jsonl")
    amap = next(r for r in apps if r["app_id"] == "amap")
    amap["travel_method_ids"] = sorted([*amap["travel_method_ids"], "hsr"])
    write_catalog_rows(root, "app-catalog.jsonl", apps)
    map_path = root / "catalog" / "map.jsonl"
    edges = catalog_rows(root, "map.jsonl") if map_path.exists() else []
    edges.append({"a": "home", "b": "hub-b", "length_m": 10000, "travel_method_ids": ["hsr"]})
    write_catalog_rows(root, "map.jsonl", sorted(edges, key=lambda r: (r["a"], r["b"])))


def test_absent_and_empty_weather_jsonl_both_fall_back_to_synthetic(tmp_path):
    """缺省 weather.jsonl 与 0 字节 weather.jsonl 等效，均回退至确定性季节合成气象。"""
    absent = copy_environment(tmp_path / "absent")
    assert not (absent / "catalog" / "weather.jsonl").exists()
    inputs_absent = load_environment(absent, metadata_loader=fixture_metadata)
    assert inputs_absent.catalog.declared_weather == {}
    assert inputs_absent.catalog.weather_date_range is None
    expected = synthetic_daily_weather(inputs_absent.catalog.weather_seed_root, "test-city", "2026-01-05")
    assert inputs_absent.catalog.daily_weather("test-city", "2026-01-05") == expected

    empty = copy_environment(tmp_path / "empty")
    (empty / "catalog" / "weather.jsonl").write_bytes(b"")
    refresh_manifest_identity(empty / "catalog")
    inputs_empty = load_environment(empty, metadata_loader=fixture_metadata)
    assert inputs_empty.catalog.declared_weather == {}
    assert inputs_empty.catalog.weather_date_range is None
    assert inputs_empty.catalog.daily_weather("test-city", "2026-01-05") == expected


def test_valid_multicity_weather_covers_window_plus_minus_one_day(tmp_path):
    """多城闭合区间恰好覆盖 [first_day - 1, last_day + 1] 时准入通过，缺前日或次日边界报错。"""
    root = copy_environment(tmp_path / "multi")
    _add_city_b(root)
    cfg_path = root / "config.toml"
    cfg = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    cfg["stop_time"] = datetime.fromisoformat("2026-01-05T20:00:00+08:00")
    cfg_path.write_text(tomlkit.dumps(cfg), encoding="utf-8", newline="\n")

    # 窗口落在 2026-01-05 单日内；[first_day - 1, last_day + 1] 为 2026-01-04..2026-01-06。
    write_catalog_rows(root, "weather.jsonl", _weather_rows(["test-city", "city-b"], "2026-01-04", "2026-01-06"))
    loaded = load_environment(root, metadata_loader=fixture_metadata)
    assert loaded.catalog.weather_date_range == ("2026-01-04", "2026-01-06")
    assert loaded.catalog.daily_weather("city-b", "2026-01-05").condition == "sunny"

    # 若 stop_time 跨入 2026-01-06，则活跃末日变为 2026-01-06，需要至少 2026-01-07。
    cfg = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    cfg["stop_time"] = datetime.fromisoformat("2026-01-06T12:00:00+08:00")
    cfg_path.write_text(tomlkit.dumps(cfg), encoding="utf-8", newline="\n")
    with pytest.raises(RegistrationError) as exc:
        load_environment(root, metadata_loader=fixture_metadata)
    assert exc.value.code == "WEATHER_COVERAGE_INVALID"

    # 补齐 2026-01-07 后通过；去掉 2026-01-04 前置日则再拒绝。
    write_catalog_rows(root, "weather.jsonl", _weather_rows(["test-city", "city-b"], "2026-01-04", "2026-01-07"))
    loaded_two_days = load_environment(root, metadata_loader=fixture_metadata)
    assert loaded_two_days.catalog.weather_date_range == ("2026-01-04", "2026-01-07")

    write_catalog_rows(root, "weather.jsonl", _weather_rows(["test-city", "city-b"], "2026-01-05", "2026-01-07"))
    with pytest.raises(RegistrationError) as exc2:
        load_environment(root, metadata_loader=fixture_metadata)
    assert exc2.value.code == "WEATHER_COVERAGE_INVALID"


def test_weather_catalog_rejects_ordering_duplicates_missing_cities_gaps_and_physics(tmp_path):
    """顺序错乱、重复键、未登记城市、漏城、断档、错位窗口、超域与雪天高温均按合约拒绝。"""
    def check_reject(rows: list[dict], expected_code: str) -> None:
        env = copy_environment(tmp_path / f"bad-{expected_code}-{len(list(tmp_path.iterdir()))}")
        _add_city_b(env)
        write_catalog_rows(env, "weather.jsonl", rows)
        with pytest.raises(RegistrationError) as exc:
            validate_catalog_files(env / "catalog")
        assert exc.value.code == expected_code

    base = _weather_rows(["test-city", "city-b"], "2026-01-04", "2026-01-06")
    # 顺序倒置
    check_reject(list(reversed(base)), "ENVIRONMENT_KIND_INVALID")
    # 重复 (city_id, local_date)
    check_reject([base[0], base[0], *base[1:]], "ENVIRONMENT_ID_DUPLICATE")
    # 未登记城市
    dangling = _weather_rows(["city-b", "ghost-city", "test-city"], "2026-01-04", "2026-01-06")
    check_reject(dangling, "ENVIRONMENT_REF_UNKNOWN")
    # 漏城
    check_reject(_weather_rows(["test-city"], "2026-01-04", "2026-01-06"), "WEATHER_COVERAGE_INVALID")
    # 日期断档（缺 2026-01-05）
    gapped = [row for row in base if row["local_date"] != "2026-01-05"]
    check_reject(gapped, "WEATHER_COVERAGE_INVALID")
    # 两城区间不一致
    mismatch = [*_weather_rows(["city-b"], "2026-01-04", "2026-01-06"),
                *_weather_rows(["test-city"], "2026-01-04", "2026-01-07")]
    check_reject(mismatch, "WEATHER_COVERAGE_INVALID")
    # 雪天 min_temp_c > 2.0
    hot_snow = [*_weather_rows(["city-b"], "2026-01-04", "2026-01-06"),
                *_weather_rows(["test-city"], "2026-01-04", "2026-01-06", condition="snow", min_t=2.1, max_t=6.0)]
    check_reject(hot_snow, "WEATHER_TEMPERATURE_CONFLICT")
    # 最低温大于最高温
    inverted = [*_weather_rows(["city-b"], "2026-01-04", "2026-01-06"),
                *_weather_rows(["test-city"], "2026-01-04", "2026-01-06", min_t=15.0, max_t=10.0)]
    check_reject(inverted, "ENVIRONMENT_NUMBER_INVALID")
    # 温度超出 [-60, 55]
    out_of_range = [*_weather_rows(["city-b"], "2026-01-04", "2026-01-06"),
                    *_weather_rows(["test-city"], "2026-01-04", "2026-01-06", min_t=-65.0, max_t=10.0)]
    check_reject(out_of_range, "ENVIRONMENT_NUMBER_INVALID")
    # 未知字段拒绝
    extra_field = [{**base[0], "wind": 3}, *base[1:]]
    check_reject(extra_field, "ENVIRONMENT_KIND_INVALID")
