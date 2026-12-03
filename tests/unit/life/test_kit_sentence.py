"""家里做的饭叫得出名字：所用的食材包存在活动上（开始凭食材包状态的事时从人物的 kit_resets 抄一份），不再从事件事后
推导；三种写法里的「M月D日」不补零（docs/design/04-simulation-engine.md「出行、内容与搜索」）。

都是纯函数或模块结构检查，不起引擎。
"""

from __future__ import annotations

import dataclasses
import inspect
from datetime import datetime
from zoneinfo import ZoneInfo

from tests.data_paths import ENVIRONMENT_ROOT
from worldmock.foundation.time.readable import clock_phrase, month_day_phrase
from worldmock.simulation_engine.observation.layers import memory_layer
from worldmock.simulation_engine.observation.layers.result_projection import public_result
from worldmock.simulation_engine.observation.memory import entries
from worldmock.simulation_engine.observation.wording import settled_text
from worldmock.simulation_engine.observation.wording.settled_text import kit_phrase
from worldmock.state.world import activity as activity_state
from worldmock.state.world.activity import KitUse

ZONE = "Asia/Shanghai"


def _epoch(*parts: int) -> int:
    """场景时区本地时刻的 epoch 秒。"""
    return int(datetime(*parts, tzinfo=ZoneInfo(ZONE)).timestamp())


def test_the_event_derivation_of_the_kit_is_gone():
    """事后推导的名字都已删除，KitUse 只有状态模型一处定义，读者签名已收窄：settled_text 没有 track_kits、KitTrack、
    EMPTY_KIT_TRACK，它的 KitUse 就是 state.world.activity.KitUse；entries 没有 activity_facts，agent_events 只收存储与
    人物；ActivityFacts 只剩三个字段；MemoryView 没有 facts。"""
    for name in ("track_kits", "KitTrack", "EMPTY_KIT_TRACK"):
        assert not hasattr(settled_text, name), name
    assert settled_text.KitUse is activity_state.KitUse
    assert not hasattr(entries, "activity_facts")
    assert list(inspect.signature(entries.agent_events).parameters) == ["store", "agent_id"]
    assert tuple(field.name for field in dataclasses.fields(settled_text.ActivityFacts)) == (
        "pauses", "endings", "app_progress")
    assert "facts" not in {field.name for field in dataclasses.fields(memory_layer.MemoryView)}
    assert not hasattr(entries.AgentEvents(), "kits")
    assert list(inspect.signature(settled_text.activity_sentence).parameters) == [
        "context", "activity", "pauses", "app_progress"]
    assert list(inspect.signature(public_result).parameters) == ["result", "inputs"]


def test_kit_phrase_has_full_and_short_forms(frozen_inputs):
    """有商品时完整式「用的是1月5日收到的扑克牌」、短式「用1月5日收到的扑克牌」；没有商品时「用的是家里原有的食材」与
    「用家里原有的食材」；短语不带前导逗号与句末标点。"""
    catalog = frozen_inputs.record(ENVIRONMENT_ROOT)["inputs"].catalog
    kit = KitUse(goods_id="playing-cards", received_at=_epoch(2026, 1, 5, 9, 30))
    home = KitUse(goods_id=None, received_at=None)
    assert kit_phrase(kit, catalog, ZONE, False) == "用的是1月5日收到的扑克牌"
    assert kit_phrase(kit, catalog, ZONE, True) == "用1月5日收到的扑克牌"
    assert kit_phrase(home, catalog, ZONE, False) == "用的是家里原有的食材"
    assert kit_phrase(home, catalog, ZONE, True) == "用家里原有的食材"


def test_month_day_phrase_does_not_pad():
    """month_day_phrase 写给定时区的本地日期「M月D日」，月与日都不补零；clock_phrase 跨日时仍是「1月5日 08:00」，同日时
    仍是「08:00」。"""
    assert month_day_phrase(_epoch(2026, 10, 10, 20, 26), ZONE) == "10月10日"
    assert month_day_phrase(_epoch(2026, 1, 5, 0, 0), ZONE) == "1月5日"
    after_midnight = _epoch(2026, 1, 6, 1, 0)
    assert (month_day_phrase(after_midnight, ZONE), month_day_phrase(after_midnight, "UTC")) == ("1月6日", "1月5日")
    moment = _epoch(2026, 1, 5, 8, 0)
    assert clock_phrase(moment, _epoch(2026, 1, 6, 9, 0), ZONE) == "1月5日 08:00"
    assert clock_phrase(moment, _epoch(2026, 1, 5, 23, 0), ZONE) == "08:00"
