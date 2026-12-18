"""完整真实足迹的区间、所有权和唯一收货不变量。"""

from copy import deepcopy
import json
import logging

import pytest

from tests.footprints.recording import artifact_rows
from tests.integration.footprints.test_acs_export import real_export
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.validation.invariants import validate_footprint_facts
from worldmock.recording_engine.validation.validation import validate_export


@pytest.fixture
def facts(real_export):
    manifest, activities = validate_export(real_export)
    events = artifact_rows(real_export, "events")
    def rows(name):
        return [json.loads(line) for line in (real_export / name).read_bytes().splitlines()]
    return events, activities, rows("purchases.jsonl"), rows("app-usage.jsonl"), manifest["checkpoint"]["state"]


@pytest.mark.parametrize("corruption", ["wrong_store", "missing_quality", "unknown_quality", "other_source_quality"])
def test_receipt_export_authenticates_the_seller_and_quality_of_each_order(facts, corruption):
    events, activities, purchases, apps, state = deepcopy(facts)
    row = next(item for item in purchases if item["fact_kind"] == "receipt")
    source = next(item["data"] for item in events if item["event_id"] == row["source_event_id"])
    if corruption == "wrong_store":
        source["store_id"] = row["store_id"] = "another-store"
    elif corruption == "missing_quality":
        del row["quality"], source["quality"]
    elif corruption == "unknown_quality":
        source["quality"] = row["quality"] = "5"
    else:
        row["quality"] = "坏" if source["quality"] == "好" else "好"
    with pytest.raises(IntegrityError, match="store or quality"):
        validate_footprint_facts(events, activities, purchases, apps, state)


@pytest.mark.parametrize("corruption", ["row_differs", "both_dropped", "goods_carries_palate", "bad_shape"])
def test_receipt_export_authenticates_the_palate_of_each_food_receipt(facts, corruption):
    """@brief 柠檬茶（饮料）的收货事件与收货行带同一份合法的胃口结论，纸巾（商品类）都不带：行与事件不同、两边都没有、
    商品类带了、两边同写不成形的对象，都以同一句英文错误拒绝；未篡改的事实照旧通过。"""
    validate_footprint_facts(*deepcopy(facts))
    events, activities, purchases, apps, state = deepcopy(facts)
    receipts = {row["goods_id"]: row for row in purchases if row["fact_kind"] == "receipt"}
    sources = {row["event_id"]: row["data"] for row in events}
    tea, tissue = receipts["lemon-tea"], receipts["tissue"]
    tea_source, tissue_source = sources[tea["source_event_id"]], sources[tissue["source_event_id"]]
    assert "palate" in tea and tea["palate"] == tea_source["palate"]
    assert "palate" not in tissue and "palate" not in tissue_source
    if corruption == "row_differs":
        changed = {"verdict": "familiar", "provided": 0.05, "applied": 0.05}
        assert changed != tea_source["palate"]
        tea["palate"] = changed
    elif corruption == "both_dropped":
        del tea["palate"], tea_source["palate"]
    elif corruption == "goods_carries_palate":
        tissue["palate"] = tissue_source["palate"] = None
    else:
        tea["palate"], tea_source["palate"] = {"verdict": "fatigued"}, {"verdict": "fatigued"}
    with pytest.raises(IntegrityError, match="^Goods receipt palate disagrees with its order or source$"):
        validate_footprint_facts(events, activities, purchases, apps, state)


def test_current_facts_pass_all_invariants(facts):
    validate_footprint_facts(*facts)


@pytest.mark.parametrize("kind", ["purchase", "receipt", "order_attempt", "app_use", "content_consumed"])
@pytest.mark.parametrize("fault", ["missing_source", "other_owner"])
def test_each_fact_requires_its_real_owned_source(facts, kind, fault):
    events, activities, purchases, apps, state = deepcopy(facts)
    row = next(row for row in purchases + apps if row["fact_kind"] == kind)
    key = "request_event_id" if kind == "order_attempt" else "source_event_id"
    if fault == "missing_source":
        row[key] = "absent"
    else:
        row["agent_id"] = 2
    with pytest.raises(IntegrityError, match="missing or owned"):
        validate_footprint_facts(events, activities, purchases, apps, state)


@pytest.mark.parametrize("fault", ["receipt_missing", "receipt_duplicate", "goods_missing", "receipt_money",
                                     "overlap", "content_outside", "content_backwards", "extra_app_field"])
def test_recomputed_fact_integrity_rejects_false_receipts_and_intervals(facts, fault):
    events, activities, purchases, apps, state = deepcopy(facts)
    receipt = next(row for row in purchases if row["fact_kind"] == "receipt")
    consumed = next(row for row in apps if row["fact_kind"] == "content_consumed")
    use = next(row for row in apps if row["fact_kind"] == "app_use")
    if fault == "receipt_missing":
        purchases.remove(receipt)
    elif fault == "receipt_duplicate":
        purchases.append(deepcopy(receipt))
    elif fault == "goods_missing":
        next(row for row in events if row["event_id"] == receipt["source_event_id"])["data"]["kind"] = "omitted"
    elif fault == "receipt_money":
        next(row for row in events if row["event_id"] == receipt["source_event_id"])["resource_changes"] = {
            "account:agent:1": -10, "account:external:scenario": 10}
    elif fault == "overlap":
        use["segments"].append(deepcopy(use["segments"][0]))
        next(row for row in activities if row["activity_id"] == use["activity_id"])["segments"] = use["segments"]
    elif fault == "content_outside":
        consumed["interval_start"] -= 1
    elif fault == "content_backwards":
        consumed["position_after"] = -1
    else:
        use["device"] = "phone"
    with pytest.raises(IntegrityError):
        validate_footprint_facts(events, activities, purchases, apps, state)


def test_goods_received_marked_recipient_asleep_is_rejected(facts):
    """Issue #26：收货事件篡改 recipient_asleep=True 必须触发导出不变量失败。"""
    events, activities, purchases, apps, state = deepcopy(facts)
    receipt = next(row for row in purchases if row["fact_kind"] == "receipt")
    source = next(item for item in events if item["event_id"] == receipt["source_event_id"])
    source["data"]["recipient_asleep"] = True
    with pytest.raises(IntegrityError, match="^Goods receipt cannot occur while recipient is asleep$"):
        validate_footprint_facts(events, activities, purchases, apps, state)


@pytest.mark.parametrize("fault", ["after_changed", "extra_energy_flow", "foreign_resource_flow", "other_owner_flow",
                                   "blank_owner_flow", "unknown_direction_flow"])
def test_body_settlement_after_state_must_follow_its_own_flows(facts, caplog, fault):
    events, activities, purchases, apps, state = deepcopy(facts)
    record = next(event for event in events if event["event_type"] == "environment_event"
                  and event["data"].get("kind") == "body_settlement" and event["data"]["resource_flows"])
    data, owner = record["data"], f"agent:{record['agent_id']}"
    if fault == "after_changed":
        data["body_settlement"]["after"]["energy_kcal"] -= 1.0
    elif fault == "extra_energy_flow":
        data["resource_flows"].append({"resource": "energy_kcal", "owner": owner, "direction": "drain",
                                       "amount": 1.0, "cause": "settle:shared:energy_kcal"})
    elif fault == "foreign_resource_flow":
        data["resource_flows"].append({"resource": "money_fen", "owner": owner, "direction": "source",
                                       "amount": 1, "cause": "settle:shared:money_fen"})
    elif fault == "other_owner_flow":
        data["resource_flows"][0]["owner"] = "agent:2"
    elif fault == "blank_owner_flow":
        data["resource_flows"][0]["owner"] = ""
    else:
        data["resource_flows"][0]["direction"] = "sink"
    message = "Body settlement after-state disagrees with its own resource flows"
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match=f"^{message}$"):
        validate_footprint_facts(events, activities, purchases, apps, state)
    assert message in caplog.text
