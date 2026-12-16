"""系统规则与身体常数由当前行为合同冻结。"""

from typing import get_args

import pytest
from worldmock.exchange_engine.definitions import constants as c
from worldmock.exchange_engine.definitions.body_constants import BODY_CONSTANTS, RESOURCE_METAS
from worldmock.exchange_engine.definitions.types import ReliefLevel


def test_fixed_travel_delivery_map_and_push_constants():
    assert c.RULES_VERSION == 12
    assert (c.CONTENT_FILTER_BATCH_SIZE, c.CONTENT_FILTER_MAX_REROLLS, c.CONTENT_FILTER_QUEUE_MAX_ITEMS) == (12, 3, 5)
    assert (c.WALKING_TRAVEL_METHOD_ID, c.WALKING_TRAVEL_METHOD_NAME, c.WALKING_METERS_PER_SECOND) == (
        "walking", "步行", 1.2)
    assert (c.DELIVERY_METERS_PER_SECOND, c.DELIVERY_PREP_SECONDS, c.DELIVERY_FEE_FEN) == (5.0, 600, 500)
    assert dict(c.GOODS_ENERGY_KCAL) == {"snack": 200, "meal": 600}
    assert c.GOODS_RELAXATION_RELIEF == 0.10
    with pytest.raises(TypeError):
        c.GOODS_ENERGY_KCAL["meal"] = 650
    assert (c.MAP_MIN_NODES, c.MAP_EDGE_LENGTH_M) == (2, (200, 2000))
    assert (c.MAP_EXTRA_EDGES(2), c.MAP_EXTRA_EDGES(3), c.MAP_EXTRA_EDGES(7)) == (0, 1, 3)
    assert c.TRAVEL_MAX_SECONDS == 86400
    assert c.WEATHER_FACTORS == {"sunny": 1.0, "cloudy": 1.0, "light_rain": 0.85, "heavy_rain": 0.7, "snow": 0.6}
    assert tuple(c.PUSH_HOURS_LOCAL) == tuple(range(8, 22))
    assert c.PUSH_SUMMARY_MAX_CHARS == 200


def test_taste_rule_constants_match_the_rule_table():
    """口味规则的十二个常数逐值等于交换引擎「吃腻与吃顺口」参数表：两个半衰期 129600 秒与 1814400 秒，四档 φ 与 α，
    品质权重，商品行与商铺行系数，两条线，放松需要的两个定额；两张档位表恰以四档为键，三张表都只读。"""
    assert (c.TASTE_FATIGUE_HALF_LIFE_SECONDS, c.TASTE_HABIT_HALF_LIFE_SECONDS) == (129600, 1814400)
    assert dict(c.TASTE_FATIGUE_PER_PORTION) == {"none": 0.0, "low": 0.75, "medium": 1.4, "high": 2.2}
    assert dict(c.TASTE_HABIT_PER_PORTION) == {"none": 0.0, "low": 0.15, "medium": 0.3, "high": 0.6}
    assert dict(c.TASTE_QUALITY_WEIGHTS) == {"好": 1.0, "中": 0.5, "坏": -2.0}
    assert c.TASTE_UNRATED_QUALITY == "中"
    assert (c.TASTE_ITEM_COEFFICIENT, c.TASTE_STORE_COEFFICIENT) == (1.0, 0.5)
    assert (c.TASTE_FATIGUE_LINE, c.TASTE_FAMILIAR_LINE) == (1.0, 1.0)
    assert (c.PALATE_FATIGUE_RELAXATION, c.PALATE_FAMILIAR_RELAXATION) == (0.06, 0.05)
    levels = set(get_args(ReliefLevel))
    assert set(c.TASTE_FATIGUE_PER_PORTION) == levels == set(c.TASTE_HABIT_PER_PORTION)
    for table, key in ((c.TASTE_FATIGUE_PER_PORTION, "medium"), (c.TASTE_HABIT_PER_PORTION, "high"),
                       (c.TASTE_QUALITY_WEIGHTS, "坏")):
        with pytest.raises(TypeError):
            table[key] = 1.0


def test_body_constant_rules_have_all_actual_actions_and_four_resources():
    body = BODY_CONSTANTS
    assert body.maximum_energy_kcal == 2400
    assert (body.hunger_threshold_kcal, body.emergency_threshold_kcal) == (800, 400)
    assert [(point.input_value, point.output_value) for point in body.food_efficiency_curve] == [
        (0, 0.9), (8, 0.9), (16, 0.85), (24, 0.8)]
    for deleted in ("basal_kcal_per_hour", "awake_sleep_debt_per_hour", "sleep_recovery_per_hour"):
        assert not hasattr(body, deleted)
    assert body.relaxation_need_per_awake_hour == 0.08
    assert dict(body.activity_met) == {
        "sleep": 0.95, "walking": 3.5, "purchase": 1.0, "search": 1.0, "assistant": 1.0, "idle": 1.0,
        "light": 1.5, "moderate": 2.0, "heavy": 5.0}
    assert set(RESOURCE_METAS) == {
        "money_fen", "energy_kcal", "sleep_deficit_hours", "relaxation_need", "social_need"}
    assert RESOURCE_METAS["money_fen"].conservation == "closed"
    assert all(meta.kind == "level" and meta.conservation == "open"
               for key, meta in RESOURCE_METAS.items() if key != "money_fen")


@pytest.mark.parametrize("retired", ["FUEL_DRIVING_DAYS", "GOODS_RECEIPT_EFFECTS", "CATEGORY_MET",
                                     "MOOD_PULSES", "ENTERTAINMENT_RELIEF_PER_HOUR", "DRIVING_METERS_PER_SECOND",
                                     "DRIVING_FARE_MINIMUM_FEN", "DRIVING_FARE_FEN_PER_METER"])
def test_obsolete_physiology_and_category_inference_is_deleted(retired):
    assert not hasattr(c, retired)
