"""执念导出与完整性校验：EXPORT_SCHEMA_VERSION=14 往返、goods_received/purchases.jsonl craving 认证、
craving_expired 冻结目录校验及篡改 fail-closed。"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import json
from zoneinfo import ZoneInfo

import pytest

from tests.footprints.recording import artifact_rows
from tests.integration.runtime_fixtures import write_agent_workspace
from tests.life.conftest import advance_next, advance_until_ready, do_at, purchase
from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from tests.life.environment_runtime import act, finish_activity, run_to_end, until_ended
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.events.models import EventDraft
from worldmock.recording_engine.export.export import EXPORT_SCHEMA_VERSION, export_run
from worldmock.recording_engine.storage.checkpoint import snapshot_directory
from worldmock.recording_engine.validation.frozen_environment import validate_frozen_environment
from worldmock.recording_engine.validation.invariants import validate_footprint_facts
from worldmock.recording_engine.validation.validation import validate_export
from worldmock.state.world.agent import CravingRow, CravingTable


def _craving_export_env(destination):
    """复制单人环境并加入一件圆梦即时电子票、一件限时错过商品与一件食材包商品。"""
    root = copy_environment(destination)
    goods = [
        *catalog_rows(root, "merchant-catalog.jsonl"),
        {"app_ids": ["bilibili"], "category": "goods", "goods_id": "concert-pass",
         "name": "音乐会电子票", "price_fen": 12000, "instant": True},
        {"app_ids": ["bilibili"], "category": "goods", "goods_id": "limited-badge",
         "name": "限定徽章", "price_fen": 5000, "instant": True,
         "sale_window": {"starts": "2026-01-05T07:00", "ends": "2026-01-05T08:15"}},
    ]
    write_catalog_rows(root, "merchant-catalog.jsonl", sorted(goods, key=lambda r: r["goods_id"]))
    contents = catalog_rows(root, "content-catalog.jsonl")
    for row in contents:
        if row["content_id"] == "c-rest":
            row["consumes_state"] = "groceries"
            row["completion_effects"] = {"food": "meal"}
    write_catalog_rows(root, "content-catalog.jsonl", contents)
    write_catalog_rows(root, "callbacks.jsonl", [
        {"state": "groceries", "initial": 1, "cap": 1, "reset_on_goods": ["tissue"]},
    ])
    return root


def _build_export(engine_factory, tmp_path):
    """运行包含圆梦收货、普通无执念商品收货、食材包收货与错过售卖窗口的完整导出。"""
    def mutate(persona, config):
        persona["psychology"]["drives"]["impulse_sensitivity"] = "high"
        persona["initial_state"]["location"] = "四季便利"
        persona["initial_state"]["relaxation_need"] = 0.65
        config["stop_time"] = config["start_time"] + timedelta(hours=1)

    engine = engine_factory(_craving_export_env(tmp_path / "env"), mutate=mutate)
    now = engine.context.state.current_time
    staged = engine.context.state.model_copy(deep=True)
    staged.agents[1].craving_table = CravingTable(rows={
        "concert-pass": CravingRow(craving_stock=1.80, last_cued_at=now),
        "limited-badge": CravingRow(craving_stock=1.50, last_cued_at=now),
    })
    staged.version += 1
    engine.context.store.commit(
        engine.context.state.model_dump(mode="json"),
        staged.model_dump(mode="json"),
        [EventDraft(event_type="environment_event", occurred_at=now, visibility="system",
                    data={"kind": "test_world_staged"})],
    )
    engine.context.state = staged

    _, buy = act(engine, "buy-both", purchase("音乐会电子票", "纸巾", "饭团"))
    assert buy.status == "in_progress"
    finish_activity(engine, buy, "buy-both")
    run_to_end(engine)
    workspace = write_agent_workspace(tmp_path / "agent")
    engine.checkpoint({"agent:1": snapshot_directory(workspace, engine.context.store.assets)})
    export_dir = tmp_path / "export"
    export_run(engine.context.store, engine.context.store.last_event_seq, export_dir)
    return export_dir


def test_craving_export_roundtrip_and_tamper_rejection(engine_factory, tmp_path):
    """导出清单版本为 14，商品类收货与 craving_expired 通过全量认证，篡改后 fail-closed。"""
    export_dir = _build_export(engine_factory, tmp_path)
    manifest, activities = validate_export(export_dir)
    assert manifest["schema_version"] == EXPORT_SCHEMA_VERSION == 14

    events = artifact_rows(export_dir, "events")
    purchases = [json.loads(line) for line in (export_dir / "purchases.jsonl").read_bytes().splitlines()]
    app_usage = [json.loads(line) for line in (export_dir / "app-usage.jsonl").read_bytes().splitlines()]
    state = manifest["checkpoint"]["state"]

    receipts = {row["goods_id"]: row for row in purchases if row["fact_kind"] == "receipt"}
    assert receipts["concert-pass"]["craving"]["verdict"] == "itching"
    assert receipts["tissue"]["craving"] is None
    assert "craving" not in receipts["rice-ball"]
    assert any(ev["event_type"] == "environment_event" and ev["data"].get("kind") == "craving_expired"
               for ev in events)

    # 1. 篡改商品收货行 craving 与来源事件不一致 -> 拒绝。
    bad_purchases = deepcopy(purchases)
    next(r for r in bad_purchases if r["fact_kind"] == "receipt" and r["goods_id"] == "concert-pass")["craving"] = None
    with pytest.raises(IntegrityError, match="^Goods receipt craving disagrees with its order or source$"):
        validate_footprint_facts(events, activities, bad_purchases, app_usage, state)

    # 2. 食材包收货篡改为非空 craving -> 冻结目录校验拒绝。
    bad_events = deepcopy(events)
    tissue_ev = next(ev for ev in bad_events if ev["event_type"] == "environment_event"
                     and ev["data"].get("kind") == "goods_received" and ev["data"]["goods_id"] == "tissue")
    tissue_ev["data"]["craving"] = {"verdict": "on_mind", "provided": 0.12, "applied": 0.12}
    with pytest.raises(IntegrityError, match="craving"):
        validate_frozen_environment(export_dir, manifest["frozen_run_manifest"], activities, bad_events)

    # 3. craving_expired 指向未声明 sale_window.ends 的商品 -> 冻结目录校验拒绝。
    bad_exp = deepcopy(events)
    exp_ev = next(ev for ev in bad_exp if ev["event_type"] == "environment_event"
                  and ev["data"].get("kind") == "craving_expired")
    exp_ev["data"]["goods_id"] = "concert-pass"
    with pytest.raises(IntegrityError, match="Craving expired event disagrees with frozen catalog"):
        validate_frozen_environment(export_dir, manifest["frozen_run_manifest"], activities, bad_exp)
