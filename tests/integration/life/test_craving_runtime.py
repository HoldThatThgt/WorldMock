"""正向渴望蓄能与冲动破例机制的端到端集成测试：搜索/助手/内容完播线索蓄能、售卖窗口门禁与原因、
共享凭证状态去重与上限抑制、圆梦收货（有品质与无品质）额外缓解与清零、错过窗口遗憾与不唤醒睡眠。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import tomlkit

from tests.life.conftest import (
    advance_next,
    advance_until_ready,
    ask_assistant,
    conclude_request,
    do_at,
    purchase,
    search_world,
    sleep,
    travel,
)
from tests.life.current_world import stage_moment
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import (
    act,
    act_group,
    events,
    finish_activity,
    observe_only,
    settle_decision,
    until_ended,
)
from worldmock.agents.prompt.prompt_schemas import validate_layer
from worldmock.exchange_engine.definitions.constants import (
    CRAVING_CONTENT_PULSE,
    CRAVING_CUE_GAIN,
    CRAVING_ITCH_RELIEF,
    CRAVING_MIND_RELIEF,
    CRAVING_MISSED_RELAXATION,
    CRAVING_SEARCH_PULSE,
)
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.events.models import EventDraft
from worldmock.simulation_engine.activities.search.search_catalog import project_goods_row
from worldmock.simulation_engine.body.craving import (
    CRAVING_FULFILLED_CAUSE,
    CRAVING_MISSED_CAUSE,
    craving_lists,
    goods_craving,
    pulse_goods_cues,
    settle_expired_cravings,
    stock_at,
    upcoming_craving_expiry_times,
)
from worldmock.simulation_engine.observation.layers.observe import ObservationBuilder
from worldmock.state.decisions.barrier import AssistantSessionOutcome, SearchSessionOutcome
from worldmock.state.world.agent import CravingRow, CravingTable


def _stage_craving(engine, table: CravingTable, agent_id: int = 1) -> None:
    """将测试人物的执念表置为指定状态并提交世界设置事件。"""
    staged = engine.context.state.model_copy(deep=True)
    staged.agents[agent_id].craving_table = table
    staged.version += 1
    draft = EventDraft(
        event_type="environment_event",
        occurred_at=staged.current_time,
        visibility="system",
        data={"kind": "test_world_staged"},
    )
    engine.context.store.commit(
        engine.context.state.model_dump(mode="json"),
        staged.model_dump(mode="json"),
        [draft],
    )
    engine.context.state = staged


def _craving_env(destination: Path, *, with_assistant: bool = False, extra_goods: list[dict] | None = None,
                 callbacks: list[dict] | None = None, content_updates: dict[str, dict] | None = None) -> Path:
    """构造含限时商品、线索词与可选个人助手/回调状态的测试环境副本。"""
    root = copy_environment(destination)
    goods = catalog_rows(root, "merchant-catalog.jsonl")
    if extra_goods:
        goods.extend(extra_goods)
        write_catalog_rows(root, "merchant-catalog.jsonl", sorted(goods, key=lambda r: r["goods_id"]))
    if content_updates:
        contents = catalog_rows(root, "content-catalog.jsonl")
        for row in contents:
            if row["content_id"] in content_updates:
                row.update(content_updates[row["content_id"]])
        write_catalog_rows(root, "content-catalog.jsonl", contents)
    if callbacks:
        write_catalog_rows(root, "callbacks.jsonl", callbacks)
    if with_assistant:
        apps = catalog_rows(root, "app-catalog.jsonl")
        apps.append({"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"})
        write_catalog_rows(root, "app-catalog.jsonl", sorted(apps, key=lambda r: r["app_id"]))
        cfg_path = root / "config.toml"
        doc = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
        doc["model_routing"]["assistant"] = "reasoner"
        doc["model_routing"]["assistant_apps"] = {"chatgpt": "reasoner"}
        cfg_path.write_bytes(tomlkit.dumps(doc).encode("utf-8"))
    return root


def _impulse(level: str = "high", relaxation: float = 0.6, location: str = "家", days: int = 2):
    """配置人物冲动敏感度、初始放松需要、起点与运行时长。"""
    def mutate(persona, config):
        persona["psychology"]["drives"]["impulse_sensitivity"] = level
        persona["initial_state"]["relaxation_need"] = relaxation
        persona["initial_state"]["location"] = location
        config["stop_time"] = config["start_time"] + timedelta(days=days)
    return mutate


def test_search_and_assistant_pulse_craving_and_project_card_and_environment(engine_factory, tmp_path):
    """搜索与个人助手命中同一商品时按 +0.50*gain 累加执念（单次去重），卡片与环境层同步显示。"""
    env = _craving_env(tmp_path / "env", with_assistant=True)
    engine = engine_factory(env, mutate=_impulse("high", relaxation=0.5))

    # 第一次搜索命中同一商品两次：只累加一次 0.50 * 1.4 = 0.70（低于 1.0，不达线）。
    _, asked = act(engine, "s1", search_world("笔记本"))
    assert asked.status == "in_progress"
    while not engine.due_searches():
        advance_next(engine)
    [(task, _)] = engine.due_searches()
    engine.complete_searches([SearchSessionOutcome(
        action_id=task.action_id, agent_id=1, activity_id=task.activity_id,
        goods_ids=("online-notebook", "online-notebook"), place_ids=(), summary="找到平台笔记本。",
    )])
    row1 = engine.context.state.agents[1].craving_table.rows["online-notebook"]
    assert row1.craving_stock == pytest.approx(CRAVING_SEARCH_PULSE * CRAVING_CUE_GAIN["high"], abs=1e-9)
    obs1 = observe_only(engine)
    assert obs1["environment_layer"]["craving"] == {"on_mind": [], "itching": []}
    validate_layer(obs1["environment_layer"])

    # 第二次咨询个人助手再次引用该商品：存量增至 ~1.40，经烦闷放大达心痒线，卡片与环境层同步出现。
    _, qa = act(engine, "a1", ask_assistant("ChatGPT", "帮我看看笔记本"))
    assert qa.status == "in_progress"
    while not engine.due_assistants():
        advance_next(engine)
    [(atask, _)] = engine.due_assistants()
    engine.complete_assistants([AssistantSessionOutcome(
        action_id=atask.action_id, agent_id=1, activity_id=atask.activity_id,
        reply="可以看看平台笔记本。", referenced_goods_ids=("online-notebook",), referenced_place_ids=(),
    )])
    completed_act = engine.context.state.activities[atask.activity_id]
    assert completed_act.data["answer"]["goods_rows"][0]["craving"] in {"on_mind", "itching"}
    obs2 = observe_only(engine)
    env_craving = obs2["environment_layer"]["craving"]
    assert "平台笔记本" in env_craving["on_mind"] or "平台笔记本" in env_craving["itching"]
    validate_layer(obs2["environment_layer"])
    validate_layer(obs2["progress_layer"])
    assert "craving" in ObservationBuilder.layer_changes(obs1, obs2)["环境层"]


def test_content_completion_pulses_matching_cue_keywords_once_and_partial_does_not(engine_factory, tmp_path):
    """完整消费匹配 cue_keywords 的地点内容时累加 +0.40*gain（每件商品至多一次），提前结束不触发蓄能。"""
    env = _craving_env(
        tmp_path / "env",
        extra_goods=[{
            "app_ids": ["bilibili"], "category": "goods", "goods_id": "vinyl-record",
            "name": "限定黑胶", "price_fen": 19900, "instant": False,
            "cue_keywords": ["测试闲聊", "合成摘要"],
        }],
    )
    engine = engine_factory(env, mutate=_impulse("high", relaxation=0.2))
    # 提前结束（伴随短购买在半途中断）不触发蓄能。
    _, (started, side_buy) = act_group(engine, "partial", do_at("家", "测试闲聊"), purchase("薯片"))
    assert started.status == "in_progress" and side_buy.status == "in_progress"
    until_ended(engine, side_buy.activity_id)
    _, stopped = act(engine, "stop-early", conclude_request(
        engine.context.state.activities[started.activity_id].name,
        engine.context.state.activities[side_buy.activity_id].name,
        summary="先不聊了",
    ))
    assert stopped.status == "completed"
    assert "vinyl-record" not in engine.context.state.agents[1].craving_table.rows

    # 完整消费命中两个关键词也只记一次 +0.40 * 1.4。
    _, full = act(engine, "full", do_at("家", "测试闲聊"))
    assert full.status == "in_progress"
    finish_activity(engine, full, "full")
    row = engine.context.state.agents[1].craving_table.rows["vinyl-record"]
    assert row.craving_stock == pytest.approx(CRAVING_CONTENT_PULSE * CRAVING_CUE_GAIN["high"], abs=1e-9)


def test_sale_window_admission_search_reasons_and_presale_on_mind_cap(engine_factory, tmp_path):
    """开售前与截止后均拒绝购买并给出中文窗口原因；开售前即使高存量也封顶心里惦记。"""
    env = _craving_env(
        tmp_path / "env",
        extra_goods=[{
            "app_ids": ["bilibili"], "category": "goods", "goods_id": "live-ticket",
            "name": "摇滚现场门票", "price_fen": 18000, "instant": True,
            "sale_window": {"starts": "2026-01-05T12:00", "ends": "2026-01-05T18:00"},
        }],
    )
    engine = engine_factory(env, mutate=_impulse("high", relaxation=0.7))
    now = engine.context.state.current_time  # 08:00，开售前
    _stage_craving(engine, CravingTable(rows={"live-ticket": CravingRow(craving_stock=1.80, last_cued_at=now)}))

    # 开售前：环境层封顶 on_mind，搜索行标「1月5日 12:00 开售」，直接购买被拒。
    obs = observe_only(engine)
    assert obs["environment_layer"]["craving"] == {"on_mind": ["摇滚现场门票"], "itching": []}
    row = project_goods_row(engine.context.inputs, engine.context.state, 1, "live-ticket", None)
    assert row["available"] is False and row["reason"] == "1月5日 12:00 开售"
    _, refused = act(engine, "buy-early", purchase("摇滚现场门票"))
    assert refused.status == "rejected" and refused.error_code == "ACTIVITY_PRECONDITION_UNMET"

    # 开售后且临近截止（<= 48h）：升级为 itching 且允许下单。
    tz = ZoneInfo(engine.context.config.timezone)
    stage_moment(engine, int(datetime(2026, 1, 5, 13, 0, tzinfo=tz).timestamp()))
    assert observe_only(engine)["environment_layer"]["craving"] == {"on_mind": [], "itching": ["摇滚现场门票"]}
    row_open = project_goods_row(engine.context.inputs, engine.context.state, 1, "live-ticket", None)
    assert row_open["available"] is True

    # 截止后：环境层抑制、搜索行标「已截止售卖」、直接购买被拒。
    stage_moment(engine, int(datetime(2026, 1, 5, 18, 0, tzinfo=tz).timestamp()))
    assert observe_only(engine)["environment_layer"]["craving"] == {"on_mind": [], "itching": []}
    row_end = project_goods_row(engine.context.inputs, engine.context.state, 1, "live-ticket", None)
    assert row_end["available"] is False and row_end["reason"] == "已截止售卖"
    _, refused_end = act(engine, "buy-late", purchase("摇滚现场门票"))
    assert refused_end.status == "rejected" and refused_end.error_code == "ACTIVITY_PRECONDITION_UNMET"


def test_shared_gain_state_deduplicates_and_caps_suppress_craving(engine_factory, tmp_path):
    """共享同一 gain_on_goods 状态的替代票券只保留净冲动最高者，达上限后全部抑制。"""
    env = _craving_env(
        tmp_path / "env",
        extra_goods=[
            {"app_ids": ["bilibili"], "category": "goods", "goods_id": "ticket-std",
             "name": "普通看台票", "price_fen": 20000, "instant": True},
            {"app_ids": ["bilibili"], "category": "goods", "goods_id": "ticket-vip",
             "name": "VIP内场票", "price_fen": 60000, "instant": True},
        ],
        callbacks=[{"state": "show_ticket", "initial": 0, "cap": 1, "reset_on_goods": [],
                    "gain_on_goods": ["ticket-std", "ticket-vip"]}],
    )
    engine = engine_factory(env, mutate=_impulse("high", relaxation=0.6))
    now = engine.context.state.current_time
    _stage_craving(engine, CravingTable(rows={
        "ticket-std": CravingRow(craving_stock=1.75, last_cued_at=now),
        "ticket-vip": CravingRow(craving_stock=1.40, last_cued_at=now),
    }))
    craving = observe_only(engine)["environment_layer"]["craving"]
    assert craving == {"on_mind": [], "itching": ["普通看台票"]}

    # 购入普通看台票后即刻电子收货：圆梦缓解 + 清零 + show_ticket 达到 cap=1，VIP 票也被抑制。
    _, bought = act(engine, "buy-std", purchase("普通看台票"))
    assert bought.status == "in_progress"
    until_ended(engine, bought.activity_id)
    assert engine.context.state.agents[1].callback_states["show_ticket"] == 1
    assert observe_only(engine)["environment_layer"]["craving"] == {"on_mind": [], "itching": []}


def test_fulfilled_instant_and_pickup_receipts_apply_bonus_relief_and_render_progress_and_memory(
    engine_factory, tmp_path
):
    """即时电子票（无品质）与到店商品（有品质）圆梦收货均叠加额外放松缓解、清零执念并渲染进度层与今天核验。"""
    env = _craving_env(
        tmp_path / "env",
        extra_goods=[{
            "app_ids": ["bilibili"], "category": "goods", "goods_id": "concert-pass",
            "name": "音乐会电子票", "price_fen": 12000, "instant": True,
        }],
    )
    engine = engine_factory(env, mutate=_impulse("high", relaxation=0.8, location="四季便利"))
    now = engine.context.state.current_time
    _stage_craving(engine, CravingTable(rows={
        "concert-pass": CravingRow(craving_stock=1.80, last_cued_at=now),
        "playing-cards": CravingRow(craving_stock=1.05, last_cued_at=now),
    }))

    # 1. 无品质即时电子票圆梦（itching：基础 0.10 + 额外 0.25）
    _, buy_pass = act(engine, "buy-pass", purchase("音乐会电子票"))
    assert buy_pass.status == "in_progress"
    until_ended(engine, buy_pass.activity_id)
    pass_receipt = next(
        ev for ev in events(engine, "environment_event")
        if ev.data.get("kind") == "goods_received" and ev.data["goods_id"] == "concert-pass"
    )
    assert "quality" not in pass_receipt.data and "palate" not in pass_receipt.data
    assert pass_receipt.data["craving"] == {"verdict": "itching", "provided": CRAVING_ITCH_RELIEF,
                                            "applied": CRAVING_ITCH_RELIEF}
    assert any(flow["cause"] == CRAVING_FULFILLED_CAUSE for flow in pass_receipt.data["resource_flows"])
    assert engine.context.state.agents[1].craving_table.rows["concert-pass"].craving_stock == 0.0

    obs = observe_only(engine)
    validate_layer(obs["progress_layer"])
    rec = next(item for item in obs["progress_layer"]["events"]
               if item["type"] == "receipt" and item["product"] == "音乐会电子票")
    assert rec["craving"] == "心心念念好久，总算拿下了" and "quality" not in rec

    # 2. 有品质到店商品圆梦（on_mind：基础 0.10 + 额外 0.12）
    finish_activity(engine, buy_pass, "buy-pass")
    obs_after = observe_only(engine)
    today_text = "".join("".join(entry.get("核验", ())) for entry in obs_after["memory_layer"]["今天"])
    assert "收到音乐会电子票：心心念念好久，总算拿下了" in today_text

    _, buy_cards = act(engine, "buy-cards", purchase("扑克牌"))
    assert buy_cards.status == "in_progress"
    until_ended(engine, buy_cards.activity_id)
    cards_receipt = next(
        ev for ev in events(engine, "environment_event")
        if ev.data.get("kind") == "goods_received" and ev.data["goods_id"] == "playing-cards"
    )
    assert "quality" in cards_receipt.data and cards_receipt.data["craving"]["verdict"] == "on_mind"
    assert cards_receipt.data["craving"]["provided"] == CRAVING_MIND_RELIEF
    validate_layer(observe_only(engine)["progress_layer"])


def test_missed_sale_window_emits_craving_expired_and_does_not_wake_sleeper(engine_factory, tmp_path):
    """未购限时商品跨过 sale_window.ends 时清零执念、加 +0.15 放松需要并记 craving_expired，睡中不唤醒。"""
    env = _craving_env(
        tmp_path / "env",
        extra_goods=[{
            "app_ids": ["bilibili"], "category": "goods", "goods_id": "limited-badge",
            "name": "限定徽章", "price_fen": 5000, "instant": True,
            "sale_window": {"starts": "2026-01-05T07:00", "ends": "2026-01-05T08:20"},
        }],
    )
    engine = engine_factory(env, mutate=_impulse("high", relaxation=0.5))
    now = engine.context.state.current_time  # 08:00
    _stage_craving(engine, CravingTable(rows={"limited-badge": CravingRow(craving_stock=1.5, last_cued_at=now)}))

    # 人物小憩 30 分钟（08:00–08:30），跨过 08:20 售卖截止时刻。
    _, nap = act(engine, "nap", sleep(30))
    assert nap.status == "in_progress"
    tz = ZoneInfo(engine.context.config.timezone)
    ends_epoch = int(datetime(2026, 1, 5, 8, 20, tzinfo=tz).timestamp())
    while engine.context.state.current_time < ends_epoch:
        advance_next(engine)
    assert engine.context.state.current_time == ends_epoch
    # 睡中不被 craving_expired 唤醒。
    assert engine.scheduling_state().ready_agent_ids == ()
    assert engine.context.state.agents[1].craving_table.rows["limited-badge"].craving_stock == 0.0
    expired = [ev for ev in events(engine, "environment_event") if ev.data.get("kind") == "craving_expired"]
    assert len(expired) == 1
    assert expired[0].data["goods_id"] == "limited-badge"
    assert expired[0].data["provided"] == CRAVING_MISSED_RELAXATION
    assert expired[0].data["applied"] == pytest.approx(CRAVING_MISSED_RELAXATION, abs=1e-9)
    assert expired[0].data["resource_flows"][0]["cause"] == CRAVING_MISSED_CAUSE

    # 醒来后进度层可见 craving_expired 记录并通过 Schema 校验。
    assert advance_until_ready(engine)
    obs = observe_only(engine)
    validate_layer(obs["progress_layer"])
    assert any(item["type"] == "craving_expired" and item["product"] == "限定徽章"
               for item in obs["progress_layer"]["events"])


def test_craving_table_guard_branches_and_saturation_bounds(engine_factory, tmp_path):
    """执念表的时钟倒退守卫、不合格与上限抑制跳过、空表卡片查询、已达上限/低于惦记线到期及零空间缓解。"""
    env = _craving_env(
        tmp_path / "env",
        extra_goods=[
            {"app_ids": ["bilibili"], "category": "goods", "goods_id": "cap-pass", "name": "限额票",
             "price_fen": 5000, "instant": True, "sale_window": {"starts": "2026-01-05T07:00", "ends": "2026-01-05T09:00"}},
            {"app_ids": ["bilibili"], "category": "goods", "goods_id": "low-pass", "name": "冷门票",
             "price_fen": 5000, "instant": True, "sale_window": {"starts": "2026-01-05T07:00", "ends": "2026-01-05T09:00"}},
        ],
        callbacks=[{"state": "cap_ticket", "initial": 1, "cap": 1, "reset_on_goods": [], "gain_on_goods": ["cap-pass"]}],
    )
    engine = engine_factory(env, mutate=_impulse("high", relaxation=0.0))
    state, inputs = engine.context.state, engine.context.inputs
    now = state.current_time
    # 1. stock_at 时钟早于 last_cued_at 报 IntegrityError；未入表商品 goods_craving 返回 None。
    with pytest.raises(IntegrityError, match="precedes last_cued_at"):
        stock_at(CravingTable(rows={"cap-pass": CravingRow(craving_stock=1.0, last_cued_at=now + 60)}), "cap-pass", now)
    assert goods_craving(state, inputs, 1, "low-pass") is None
    # 2. pulse_goods_cues 对非执念食品与已达凭证上限商品均跳过且原样返回人物对象。
    assert pulse_goods_cues(state, inputs, 1, ["lemon-tea", "cap-pass"], 0.5) is state.agents[1]
    # 3. 含非执念商品、已达上限限时品与低于惦记线限时品的执念表：清单跳过食品，到期清零且不发遗憾。
    _stage_craving(engine, CravingTable(rows={
        "lemon-tea": CravingRow(craving_stock=1.5, last_cued_at=now),
        "cap-pass": CravingRow(craving_stock=1.5, last_cued_at=now),
        "low-pass": CravingRow(craving_stock=0.5, last_cued_at=now),
    }))
    staged = engine.context.state
    assert craving_lists(staged, inputs, 1) == {"on_mind": [], "itching": []}
    assert upcoming_craving_expiry_times(staged, inputs) == []
    ends = int(datetime(2026, 1, 5, 9, 0, tzinfo=ZoneInfo(inputs.config.timezone)).timestamp())
    expired_state, drafts = settle_expired_cravings(staged, inputs, now, ends)
    assert drafts == [] and expired_state.agents[1].craving_table.rows["low-pass"].craving_stock == 0.0
    # 4. 放松需要已为 0.0 时购入收货圆梦实得为 0.0 且无 craving:fulfilled 分录。
    _stage_craving(engine, CravingTable(rows={"low-pass": CravingRow(craving_stock=1.8, last_cued_at=now)}))
    _, buy_zero = act(engine, "buy-zero", purchase("冷门票"))
    assert buy_zero.status == "in_progress"
    until_ended(engine, buy_zero.activity_id)
    receipt = next(ev for ev in events(engine, "environment_event")
                   if ev.data.get("kind") == "goods_received" and ev.data["goods_id"] == "low-pass")
    assert receipt.data["craving"]["applied"] == 0.0
    assert not any(flow["cause"] == CRAVING_FULFILLED_CAUSE for flow in receipt.data["resource_flows"])
