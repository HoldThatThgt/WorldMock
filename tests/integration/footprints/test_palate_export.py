"""@brief 真实导出带胃口结论并通过认证：收货事件、收货行与做完供餐的事的完成效果证据
（docs/design/05-recording-engine.md「事件与来源」「数字足迹」）。

都经真实请求、引擎、SQLite 与导出：人物同一样东西吃两份就腻（重样厌倦度 medium），不会吃顺口（熟店依恋度 none）。
收货一侧在四季便利一次买两份柠檬茶；做完供餐的事一侧在 meal_environment 里把供一餐的「测试休息」连做两遍。
"""

from __future__ import annotations

import pytest

from tests.footprints.recording import artifact_rows, export_completed, short_window
from tests.life.conftest import conclude_request, do_at, purchase
from tests.life.environment_inputs import meal_environment
from tests.life.environment_runtime import act, finish_activity, one_hour, until_ended
from worldmock.recording_engine.validation.validation import validate_export

#: 腻着吃的那一份：放松需要整份加了定额 0.06（数值只维护在交换引擎）。
_FATIGUED_PORTION = {"verdict": "fatigued", "provided": pytest.approx(0.06, abs=1e-9),
                     "applied": pytest.approx(0.06, abs=1e-9)}
#: 完成效果三个效果成员，按分录次序。
_EFFECT_MEMBERS = ("food", "relaxation_relief", "social_relief")


def _tired_of_repeats(persona):
    """@brief 档位：同一样东西吃两份就腻，不会吃顺口。"""
    persona["psychology"]["drives"]["repeat_fatigue"] = "medium"
    persona["psychology"]["drives"]["familiar_attachment"] = "none"


def _shop_hour(persona, config):
    """@brief short_window 的一小时运行（开局在四季便利），再设档位。"""
    short_window(persona, config)
    _tired_of_repeats(persona)


def _hungry_hour(persona, config):
    """@brief 一小时的运行，初始能量 1,000，再设档位。"""
    one_hour(persona, config)
    persona["initial_state"]["energy_kcal"] = 1000.0
    _tired_of_repeats(persona)


def _palate_flows(event):
    """@brief 一条事件上胃口那一笔的分录。"""
    return [flow for flow in event["data"]["resource_flows"] if flow["cause"] == "palate:verdict"]


def test_two_lemon_teas_export_their_palate_on_the_events_and_the_receipt_rows(engine_factory, tmp_path):
    """@brief 第一份柠檬茶没有胃口结论，也没有那一笔；第二份腻了：事件带整份定额的结论，末尾一条放松需要的 source 分录
    数额等于实得，顶层 applied 仍只是饮料缓解的分录之和；导出的两条收货行带同样的结论，「收到」经历行不带；认证通过。"""
    engine = engine_factory(mutate=_shop_hour)
    _, result = act(engine, "teas", purchase("柠檬茶", "柠檬茶"))
    assert result.status == "in_progress", result.error_code
    finish_activity(engine, result, "teas")
    directory = tmp_path / "export"
    _, events, _ = export_completed(engine, directory)
    first, second = [row for row in events if row["data"].get("kind") == "goods_received"]
    assert (first["data"]["goods_id"], second["data"]["goods_id"]) == ("lemon-tea", "lemon-tea")
    assert first["data"]["palate"] is None and _palate_flows(first) == []
    palate = second["data"]["palate"]
    assert palate == _FATIGUED_PORTION
    assert second["data"]["resource_flows"][-1] == {
        "resource": "relaxation_need", "owner": "agent:1", "direction": "source",
        "amount": pytest.approx(0.06, abs=1e-9), "cause": "palate:verdict"}
    assert second["data"]["resource_flows"][-1]["amount"] == palate["applied"]
    assert _palate_flows(second) == [second["data"]["resource_flows"][-1]]
    for row in (first, second):
        relief = [flow["amount"] for flow in row["data"]["resource_flows"] if flow["cause"] == "goods:receipt"]
        assert row["data"]["applied"] == sum(relief)
    receipts = [row for row in artifact_rows(directory, "purchases") if row["fact_kind"] == "receipt"]
    by_source = {row["source_event_id"]: row for row in receipts}
    assert [by_source[row["event_id"]]["palate"] for row in (first, second)] == [None, palate]
    received = [row for row in artifact_rows(directory, "verified_experiences") if row["kind"] == "received"]
    assert len(received) == 2 and all("palate" not in row for row in received)
    validate_export(directory)


def test_doing_the_meal_twice_exports_the_palate_member_and_its_entry(engine_factory, tmp_path):
    """@brief 供一餐的「测试休息」连做两遍：第一遍的胃口结论为 null、没有那一笔；第二遍腻了，原因为 palate:verdict 的
    那条分录恰排在完成效果成员的分录之后、其余分录之前，数额等于实得；认证通过。"""
    engine = engine_factory(meal_environment(tmp_path / "meal"), mutate=_hungry_hour)
    for label in ("first", "second"):
        _, rest = act(engine, label, do_at("家", "测试休息"))
        assert rest.status == "in_progress", rest.error_code
        until_ended(engine, rest.activity_id)
        name = engine.context.state.activities[rest.activity_id].name
        _, concluded = act(engine, f"{label}-conclude", conclude_request(name), "conclude_activity")
        assert concluded.status == "completed", concluded.error_code
    directory = tmp_path / "export"
    _, events, _ = export_completed(engine, directory)
    first, second = [row for row in events if row["event_type"] == "activity_progress"
                     and (row["data"].get("content") or {}).get("completion_effects") is not None]
    assert first["data"]["content"]["completion_effects"]["palate"] is None and _palate_flows(first) == []
    effects = second["data"]["content"]["completion_effects"]
    assert effects["food"] is not None and effects["palate"]["verdict"] == "fatigued"
    assert effects["palate"] == _FATIGUED_PORTION
    flows = second["data"]["resource_flows"]
    settled = [effects[name]["applied"] for name in _EFFECT_MEMBERS
               if effects[name] is not None and effects[name]["applied"] > 0]
    [entry] = _palate_flows(second)
    assert settled and flows.index(entry) == len(settled)
    assert [flow["amount"] for flow in flows[:len(settled)]] == settled
    assert (entry["resource"], entry["owner"], entry["direction"]) == ("relaxation_need", "agent:1", "source")
    assert entry["amount"] == effects["palate"]["applied"]
    validate_export(directory)
