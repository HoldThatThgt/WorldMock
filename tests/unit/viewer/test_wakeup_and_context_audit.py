"""@brief 唤醒现场穿透、七层无损切片、块级对照、双路径思考提取与子会话审计测试。"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from tools.run_viewer.indexer import build_cache_path, ensure_synced
from tools.run_viewer.models import CacheLayout, QueryScope
from tools.run_viewer.sources import detect_source
from tools.run_viewer.wakeup_inspector import (
    compare_request_blocks,
    extract_reasoning_text,
    inspect_wakeup,
    parse_request_layers,
    query_wakeups,
)
from tools.run_viewer.wording_adapter import load_viewer_catalog
from worldmock.agents.prompt.tool_groups import compact_tool_layer

ROOT = Path(__file__).resolve().parents[3]
VIEWER_CONTEXT = json.loads((ROOT / "tests" / "fixtures" / "viewer-context.json").read_text(encoding="utf-8"))
WORDING_CASES = json.loads((ROOT / "tests" / "fixtures" / "display-wording-cases.json").read_text(encoding="utf-8"))
_LAYER_KEYS = ("persona", "memory", "todo", "tool", "environment", "progress")


def _wrap_req(request: dict, purpose: str | None = None) -> dict:
    """@brief 将请求体包装成 model_request 事件字典。"""
    data = {"phase": "request", "request": copy.deepcopy(request)}
    if purpose is not None:
        data["purpose"] = purpose
    return {"event_type": "model_request", "data": data}


def _freeze_catalog(root: Path) -> dict[str, dict]:
    """@brief 写入最小冻结目录素材供测试唤醒审计使用。"""
    assets_dir = root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    mapping = {
        "apps": "catalog/app-catalog.jsonl",
        "contents": "catalog/content-catalog.jsonl",
        "goods": "catalog/merchant-catalog.jsonl",
        "locations": "catalog/location.jsonl",
        "travel_methods": "catalog/travel-method.jsonl",
    }
    assets: dict[str, dict] = {}
    for section, key in mapping.items():
        raw = ("\n".join(json.dumps(r, ensure_ascii=False) for r in WORDING_CASES["catalog"][section]) + "\n").encode(
            "utf-8"
        )
        sha = hashlib.sha256(raw).hexdigest()
        (assets_dir / sha).write_bytes(raw)
        assets[key] = {"sha256": sha, "size_bytes": len(raw), "media_type": "text/plain"}
    return assets


def _compact_action_request() -> dict:
    """@brief 将 viewer-context.json 的工具层转为紧凑 groups 形态。"""
    req = copy.deepcopy(VIEWER_CONTEXT["action"])
    layers = json.loads(req["messages"][1]["content"])
    for idx, layer in enumerate(layers):
        if layer.get("layer") == "工具层" and "targets" in layer:
            layers[idx] = compact_tool_layer(layer)
    req["messages"][1]["content"] = json.dumps(layers, ensure_ascii=False, separators=(",", ":"))
    return req


def _build_wakeup_export(root: Path) -> Path:
    """@brief 构造含拒绝、Compaction、提醒、role=tool 差量、search_session 与 assistant_session 的导出目录。"""
    root.mkdir(parents=True, exist_ok=True)
    assets = _freeze_catalog(root)
    t0 = 1767571200

    req1 = copy.deepcopy(VIEWER_CONTEXT["action"])
    req2 = _compact_action_request()
    # 在 req2 的进度层注入提醒事务记录，并加入入站 role="tool" 边界差量。
    layers2 = json.loads(req2["messages"][1]["content"])
    layers2[5]["events"] = [{"occurred_at": "2026-01-05T08:15:00+08:00", "type": "errand_reminder", "errand": "买纸巾"}]
    req2["messages"][1]["content"] = json.dumps(layers2, ensure_ascii=False, separators=(",", ":"))
    req2["messages"].extend([
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "先确认上次状态。",
            "tool_calls": [{"id": "tc-prev", "type": "function", "function": {"name": "continue_activity",
                                                                                 "arguments": '{"reason":null}'}}],
        },
        {
            "role": "tool",
            "tool_call_id": "tc-prev",
            "content": json.dumps({
                "ok": True,
                "boundary": {"occurred_at": "2026-01-05T08:15:00+08:00"},
                "changes": {"进度层": {"added": ["errand_reminder:买纸巾"]}},
                "result": {"status": "resumed"},
            }, ensure_ascii=False),
        },
    ])

    obs_base = {
        "agent_id": 1,
        "location_id": "home",
        "balance_fen": 12500,
        "body": {
            "levels": {"appetite": "不饿", "sleepiness": "清醒"},
            "values": {"energy_kcal": 1800.0, "sleep_deficit_hours": 0.5,
                       "relaxation_need": 0.2, "social_need": 0.1},
        },
        "active_activities": [],
        "paused_activities": [],
        "errand_bindings": [{"errand_id": "err-1", "name": "买纸巾", "item": "纸巾"}],
        "tool_layer": json.loads(req2["messages"][1]["content"])[3],
    }

    search_req = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "你是搜索子会话助手。"},
            {"role": "user", "content": '{"query": "纸巾", "prefer": null}'},
        ],
        "tools": [{"type": "function", "function": {"name": "search_goods"}}],
    }
    assistant_req = {
        "model": "test-gpt-assistant",
        "messages": [
            {"role": "system", "content": "你是个人助手应用 ChatGPT。"},
            {"role": "user", "content": '{"current_prompt": "今天买什么纸巾合适", "prior_turns": []}'},
        ],
        "tools": [{"type": "function", "function": {"name": "query_memories"}}],
    }

    raw_events = [
        # wakeup-1: 含 provider_specific_fields 思考与业务拒绝 + self_note
        ("decision_started", t0, "wakeup-1", None, {"wakeup_id": "wakeup-1", "wake_reasons": ["session_open"]}),
        ("observation", t0, "wakeup-1", None, obs_base),
        ("model_request", t0, "wakeup-1", None, {"phase": "request", "call_id": "c1", "attempt": 1, "request": req1}),
        ("model_response", t0, "wakeup-1", None, {
            "phase": "response",
            "call_id": "c1",
            "response": {
                "model": "test-model",
                "choices": [{
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": "",
                        "provider_specific_fields": {"reasoning_content": "试试直接点单。"},
                        "tool_calls": [{
                            "id": "call-rej",
                            "type": "function",
                            "function": {"name": "start_side_activity",
                                         "arguments": '{"action":"purchase","target":["纸巾"],"detail":null,"prefer":null}'},
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 500, "completion_tokens": 20, "total_tokens": 520},
            },
        }),
        ("action_requested", t0, "wakeup-1", None, {
            "tool_name": "start_side_activity",
            "tool_call_id": "call-rej",
            "request": {"action": "purchase", "target": ["纸巾"], "detail": None, "prefer": None},
            "self_note": "先买一包纸巾",
        }),
        ("action_rejected", t0, "wakeup-1", None, {
            "error_code": "ACTION_REQUEST_INVALID",
            "reason": "Mock rejection for audit test",
            "fix": "Use search_world first",
        }),
        # consolidation 调用（purpose=None 但非 action 阶段），不应污染后续 action 轮次的 diff 基线。
        ("model_request", t0 + 600, None, None, {
            "phase": "request",
            "call_id": "c-consol",
            "attempt": 1,
            "request": {
                "model": "test-model",
                "messages": [
                    {"role": "system", "content": "你是记忆巩固助手。"},
                    {"role": "user", "content": "整理当日记忆。"},
                ],
            },
        }),
        ("model_response", t0 + 601, None, None, {
            "phase": "response",
            "call_id": "c-consol",
            "response": {"model": "test-model", "choices": [{"index": 0, "message": {"content": "已整理。"}}],
                         "usage": {"prompt_tokens": 80, "completion_tokens": 5, "total_tokens": 85}},
        }),
        # errand_reminded 由系统发出，wakeup_id=None，载荷为 {kind, errand}
        ("environment_event", t0 + 900, None, None, {
            "kind": "errand_reminded",
            "errand": {
                "errand_id": "err-1",
                "name": "买纸巾",
                "product_id": "tissue",
                "reminded_at": t0 + 900,
            },
        }),
        # wakeup-2: Compaction + 差量 + search_session + assistant_session
        ("decision_started", t0 + 900, "wakeup-2", None, {
            "wakeup_id": "wakeup-2",
            "wake_reasons": ["reminder_due"],
        }),
        ("environment_event", t0 + 900, "wakeup-2", None, {
            "kind": "day_session_compacted",
            "compaction_count": 1,
            "compacted_through_seq": 6,
            "before_tokens": 24000,
            "after_tokens": 6000,
            "folded_groups": 3,
            "kept_tail_groups": 1,
            "fold_summary": {"饮食": ["早饭未吃"]},
        }),
        ("observation", t0 + 900, "wakeup-2", None, obs_base),
        ("model_request", t0 + 900, "wakeup-2", None, {
            "phase": "request",
            "call_id": "c2",
            "attempt": 1,
            "request": req2,
        }),
        ("model_response", t0 + 900, "wakeup-2", None, {
            "phase": "response",
            "call_id": "c2",
            "response": {
                "model": "test-model",
                "choices": [{
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "content": "",
                        "reasoning_content": "先搜索再问助手。",
                        "tool_calls": [
                            {"id": "call-search", "type": "function",
                             "function": {"name": "search_world",
                                          "arguments": '{"query":"纸巾","prefer":null}'}},
                            {"id": "call-assist", "type": "function",
                             "function": {"name": "ask_assistant",
                                          "arguments": '{"app_id":"chatgpt","prompt":"推荐纸巾"}'}},
                        ],
                    },
                }],
                "usage": {
                    "prompt_tokens": 900,
                    "completion_tokens": 40,
                    "total_tokens": 940,
                    "prompt_tokens_details": {"cached_tokens": 600},
                },
            },
        }),
        ("action_requested", t0 + 900, "wakeup-2", None, {
            "tool_name": "search_world",
            "tool_call_id": "call-search",
            "request": {"query": "纸巾", "prefer": None},
            "action_id": "act-req-search",
        }),
        ("action_requested", t0 + 900, "wakeup-2", None, {
            "tool_name": "ask_assistant",
            "tool_call_id": "call-assist",
            "request": {"app_id": "chatgpt", "prompt": "推荐纸巾"},
            "action_id": "act-req-assist",
        }),
        ("model_request", t0 + 901, "wakeup-2", "act-search", {
            "phase": "request",
            "purpose": "search_session",
            "call_id": "cs1",
            "attempt": 1,
            "request": search_req,
        }),
        ("model_response", t0 + 902, "wakeup-2", "act-search", {
            "phase": "response",
            "purpose": "search_session",
            "call_id": "cs1",
            "response": {
                "model": "deepseek-chat",
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "content": "",
                    "reasoning_content": "先搜索商品目录。",
                    "tool_calls": [{"id": "sub-tc-1", "type": "function",
                                    "function": {"name": "search_goods", "arguments": '{"query":"纸巾"}'}}],
                }}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 12, "total_tokens": 112},
            },
        }),
        ("model_request", t0 + 903, "wakeup-2", "act-search", {
            "phase": "request",
            "purpose": "search_session",
            "call_id": "cs2",
            "attempt": 1,
            "request": {
                "model": "deepseek-chat",
                "messages": [
                    *search_req["messages"],
                    {"role": "assistant", "content": "", "tool_calls": [
                        {"id": "sub-tc-1", "type": "function",
                         "function": {"name": "search_goods", "arguments": '{"query":"纸巾"}'}}]},
                    {"role": "tool", "tool_call_id": "sub-tc-1",
                     "content": json.dumps({"goods": [{"name": "纸巾", "price_fen": 600}]}, ensure_ascii=False)},
                ],
                "tools": search_req["tools"],
            },
        }),
        ("model_response", t0 + 904, "wakeup-2", "act-search", {
            "phase": "response",
            "purpose": "search_session",
            "call_id": "cs2",
            "response": {
                "model": "deepseek-chat",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "content": "找到四季便利纸巾。",
                    "reasoning_content": "目录中只有四季便利售卖纸巾。",
                }}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 15, "total_tokens": 135},
            },
        }),
        ("action_result", t0 + 905, "wakeup-2", "act-search", {
            "status": "completed",
            "action_id": "act-req-search",
            "data": {
                "activity": {
                    "activity_id": "act-search", "agent_id": 1, "kind": "search",
                    "location_id": "home", "status": "completed",
                    "data": {
                        "action": "search", "query": "纸巾", "app_id": None,
                        "answer": {
                            "summary": "四季便利有售纸巾",
                            "goods_rows": [{"goods_id": "tissue", "name": "纸巾", "price_fen": 600}],
                            "place_rows": [{"location_id": "store", "name": "四季便利"}],
                        },
                    },
                },
            },
        }),
        ("model_request", t0 + 906, "wakeup-2", "act-assist", {
            "phase": "request",
            "purpose": "assistant_session",
            "call_id": "ca1",
            "attempt": 1,
            "request": assistant_req,
        }),
        ("model_response", t0 + 907, "wakeup-2", "act-assist", {
            "phase": "response",
            "purpose": "assistant_session",
            "call_id": "ca1",
            "response": {
                "model": "test-gpt-assistant",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "content": "推荐四季便利的纸巾。",
                    "provider_specific_fields": {"reasoning_content": "结合价格给出推荐。"},
                }}],
                "usage": {"prompt_tokens": 140, "completion_tokens": 20, "total_tokens": 160},
            },
        }),
        ("action_result", t0 + 910, "wakeup-2", "act-assist", {
            "status": "completed",
            "action_id": "act-req-assist",
            "data": {
                "activity": {
                    "activity_id": "act-assist", "agent_id": 1, "kind": "assistant",
                    "location_id": "home", "status": "completed",
                    "data": {
                        "action": "assistant", "app_id": "chatgpt", "prompt": "推荐纸巾",
                        "answer": {
                            "reply": "去四季便利买纸巾。",
                            "goods_rows": [{"goods_id": "tissue", "name": "纸巾", "price_fen": 600}],
                            "place_rows": [{"location_id": "store", "name": "四季便利"}],
                        },
                    },
                },
            },
        }),
        ("model_request", t0 + 911, "wakeup-2", None, {
            "phase": "request",
            "purpose": "content_filter",
            "call_id": "cf1",
            "attempt": 1,
            "request": {
                "model": "deepseek-chat",
                "messages": [
                    {"role": "system", "content": "你是内容过滤器。"},
                    {"role": "user", "content": '{"channel":"interact","candidates":[]}'},
                ],
                "tools": [{"type": "function", "function": {"name": "submit_content_filter"}}],
            },
        }),
        ("model_response", t0 + 912, "wakeup-2", None, {
            "phase": "response",
            "purpose": "content_filter",
            "call_id": "cf1",
            "response": {
                "model": "deepseek-chat",
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "content": "",
                    "tool_calls": [{"id": "cf-tc-1", "type": "function", "function": {
                        "name": "submit_content_filter",
                        "arguments": '{"selected_ids":[],"mode":"empty","reason":"无合适内容。"}',
                    }}],
                }}],
                "usage": {"prompt_tokens": 90, "completion_tokens": 12, "total_tokens": 102},
            },
        }),
        # wakeup-3: 常规无异常唤醒
        ("decision_started", t0 + 1800, "wakeup-3", None, {"wakeup_id": "wakeup-3", "wake_reasons": ["planned_end"]}),
        ("observation", t0 + 1800, "wakeup-3", None, obs_base),
        ("model_request", t0 + 1800, "wakeup-3", None, {"phase": "request", "call_id": "c3", "attempt": 1, "request": req1}),
        ("model_response", t0 + 1800, "wakeup-3", None, {
            "phase": "response",
            "call_id": "c3",
            "response": {"model": "test-model", "choices": [{"index": 0, "message": {"content": "休息。"}}],
                         "usage": {"prompt_tokens": 400, "completion_tokens": 10, "total_tokens": 410}},
        }),
    ]

    events = []
    req_event_id_by_call: dict[str, str] = {}
    for seq, (etype, ts, wid, aid, data) in enumerate(raw_events, start=1):
        eid = f"evt-{seq}"
        caused_by: list[str] = []
        if etype == "model_request":
            req_event_id_by_call[data["call_id"]] = eid
        elif etype == "model_response":
            caused_by = [req_event_id_by_call[data["call_id"]]]
        action_id = data.get("action_id") or (f"act-{wid}" if wid else None)
        events.append({
            "event_seq": seq,
            "event_id": eid,
            "run_id": "wakeup-audit-run",
            "occurred_at": ts,
            "recorded_at": "2026-01-05T00:00:00+00:00",
            "agent_id": 1,
            "wakeup_id": wid,
            "action_id": action_id,
            "activity_id": aid,
            "event_type": etype,
            "visibility": "system" if etype == "environment_event" else "agent",
            "source_kind": "model" if etype.startswith("model_") else "environment",
            "state_version_before": 0,
            "state_version_after": 1,
            "resource_changes": {},
            "caused_by": caused_by,
            "data": data,
        })

    (root / "events.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in events) + "\n",
        encoding="utf-8",
    )
    window = {
        "start": "2026-01-05T00:00:00+08:00",
        "end": "2026-01-06T00:00:00+08:00",
        "timezone": "Asia/Shanghai",
    }
    run_manifest = {
        "schema_version": 11,
        "run_id": "wakeup-audit-run",
        "source_group_id": "wakeup-audit-group",
        "agent_ids": [1],
        "window": window,
        "environment_assets": assets,
        "lineage": [],
    }
    export_manifest = {
        "schema_version": 14,
        "run_id": "wakeup-audit-run",
        "source_group_id": "wakeup-audit-group",
        "window": window,
        "frozen_run_manifest": run_manifest,
        "artifacts": {"events": {"path": "events.jsonl", "rows": len(events), "sha256": "0" * 64}},
        "lineage": [],
    }
    (root / "manifest.json").write_text(json.dumps(export_manifest, ensure_ascii=False), encoding="utf-8")
    return root


def test_parse_request_layers_on_viewer_context_fixture():
    """@brief 逐条消费 viewer-context.json 的单轮与多轮差量请求，验证无损七层切片与阶段识别。"""
    parsed_action = parse_request_layers(_wrap_req(VIEWER_CONTEXT["action"]))
    assert parsed_action["stage"] == "action"
    assert parsed_action["warnings"] == []
    user_blocks = [b for b in parsed_action["blocks"] if b.get("key") in _LAYER_KEYS]
    assert [b["key"] for b in user_blocks] == list(_LAYER_KEYS)
    assert "".join(b["text"] for b in user_blocks) == VIEWER_CONTEXT["action"]["messages"][1]["content"]
    assert parsed_action["tool_chars"] > 0
    assert parsed_action["message_chars"] > 0

    parsed_loop = parse_request_layers(_wrap_req(VIEWER_CONTEXT["in_loop"]))
    assert parsed_loop["stage"] == "action"
    assert parsed_loop["warnings"] == []
    roles = [b.get("role") for b in parsed_loop["blocks"]]
    assert "assistant" in roles and "tool" in roles

    # 非行动请求与非法 JSON 层必须保真且不崩溃
    other = copy.deepcopy(VIEWER_CONTEXT["action"])
    other["messages"][0]["content"] = json.dumps({"layer": "系统层", "role": "依据人物记忆回答问题。", "rules": []})
    other.pop("tools", None)
    parsed_other = parse_request_layers(_wrap_req(other))
    assert parsed_other["stage"] == "other"
    assert parsed_other["tool_chars"] == 0

    malformed = copy.deepcopy(VIEWER_CONTEXT["action"])
    malformed["messages"][1]["content"] = "broken JSON"
    parsed_bad = parse_request_layers(_wrap_req(malformed))
    assert parsed_bad["warnings"]
    assert any(b.get("text") == "broken JSON" for b in parsed_bad["blocks"])


def test_compare_request_blocks_and_dual_reasoning_extraction():
    """@brief 验证块级 diff 识别等长替换/增删与双路径 reasoning_content 提取。"""
    before = parse_request_layers(_wrap_req(VIEWER_CONTEXT["action"]))
    changed_req = copy.deepcopy(VIEWER_CONTEXT["action"])
    assert "小雨" in changed_req["messages"][1]["content"]
    changed_req["messages"][1]["content"] = changed_req["messages"][1]["content"].replace("小雨", "晴天")
    after = parse_request_layers(_wrap_req(changed_req))

    diff = compare_request_blocks(after["blocks"], before["blocks"])
    env_diff = next(item for item in diff if item["key"] == "environment")
    tool_diff = next(item for item in diff if item["key"] == "tool")
    assert env_diff["status"] == "changed"
    assert tool_diff["status"] == "unchanged"

    removed_diff = compare_request_blocks(after["blocks"][1:], before["blocks"])
    assert any(item["status"] == "removed" for item in removed_diff)

    assert extract_reasoning_text({"choices": [{"message": {"reasoning_content": "直接思考"}}]}) == "直接思考"
    assert (
        extract_reasoning_text(
            {"choices": [{"message": {"content": "ok", "provider_specific_fields": {"reasoning_content": "兼容字段"}}}]}
        )
        == "兼容字段"
    )
    assert extract_reasoning_text({"role": "assistant", "reasoning_content": "历史轮思考"}) == "历史轮思考"
    assert extract_reasoning_text({"role": "assistant", "content": "无思考"}) is None


def test_inspect_wakeup_delta_compaction_subsessions_and_full_audit(tmp_path):
    """@brief 端到端验证异常过滤、Compaction、提醒事务、工具层 groups 展开、子会话与完整审计。"""
    export_dir = _build_wakeup_export(tmp_path / "export")
    identity = detect_source(export_dir)
    catalog = load_viewer_catalog(identity)
    layout = CacheLayout(cache_path=build_cache_path(identity, tmp_path / "cache"), identity=identity)
    ensure_synced(layout, catalog)

    all_wakeups = query_wakeups(layout, QueryScope(start=None, end=None, agent_id=1), only_anomalies=False)
    assert all_wakeups["total"] == 3
    anomalies = query_wakeups(layout, QueryScope(start=None, end=None, agent_id=1), only_anomalies=True)
    anomaly_ids = {item["wakeup_id"] for item in anomalies["items"]}
    assert "wakeup-1" in anomaly_ids and "wakeup-2" in anomaly_ids
    assert "wakeup-3" not in anomaly_ids

    w1 = inspect_wakeup(layout, catalog, "wakeup-1", include_full=False)
    assert w1["turns"][0]["reasoning_content"] == "试试直接点单。"
    rejected_tc = w1["turns"][0]["tool_calls"][0]
    assert rejected_tc["action_outcome"]["status"] == "rejected"
    assert rejected_tc["action_outcome"]["error_code"] == "ACTION_REQUEST_INVALID"
    assert rejected_tc["action_outcome"].get("self_note") == "先买一包纸巾"

    w2 = inspect_wakeup(layout, catalog, "wakeup-2", include_full=False)
    assert w2["wakeup"]["prev_wakeup_id"] == "wakeup-1"
    assert w2["wakeup"]["next_wakeup_id"] == "wakeup-3"
    assert any("买纸巾" in str(item) for item in w2["wakeup"]["reminded_errands"])
    assert w2["compaction"]["compacted"] is True
    assert w2["compaction"]["before_tokens"] == 24000
    assert w2["compaction"]["after_tokens"] == 6000
    assert w2["compaction"]["folded_groups"] == 3
    assert w2["compaction"]["kept_tail_groups"] == 1
    assert w2["incoming_boundary"]
    assert w2["situation"]["gate"]["main_slot_busy"] is False
    assert w2["full_audit"] is None

    subs = w2["turns"][0]["sub_sessions"]
    sub_kinds = {sub["kind"] for sub in subs}
    assert sub_kinds == {"search_session", "assistant_session", "content_filter"}
    for sub in subs:
        assert sub["turns"]
        if sub["kind"] in {"search_session", "assistant_session"}:
            assert sub["fact_guard_result"]["goods_rows"]
            assert sub["fact_guard_result"]["place_rows"]
    cf_sub = next(sub for sub in subs if sub["kind"] == "content_filter")
    assert cf_sub["label"] == "内容过滤重抽"
    assert len(w2["turns"]) == 1
    search_sub = next(sub for sub in subs if sub["kind"] == "search_session")
    assert search_sub["turns"][0]["tool_calls"][0]["tool_response"]["goods"][0]["name"] == "纸巾"

    w2_full = inspect_wakeup(layout, catalog, "wakeup-2", include_full=True)
    assert w2_full["full_audit"]
    audit_turn = w2_full["full_audit"][0]
    assert [b["key"] for b in audit_turn["blocks"] if b.get("key") in _LAYER_KEYS] == list(_LAYER_KEYS)
    assert any("工具层门禁" in item["label"] for item in audit_turn["drill_items"])
    # 必须经 expand_tool_layer 展开 groups 为逐目标下钻条目。
    assert any("公司" in item["label"] for item in audit_turn["drill_items"])
    assert audit_turn["diff"]
    # 必须跳过中间的 consolidation 调用，严格对比 wakeup-1 的 action 七层块。
    assert any(d["key"] == "persona" and d["status"] == "unchanged" for d in audit_turn["diff"])
    assert audit_turn["raw_request"] and audit_turn["raw_response"]
