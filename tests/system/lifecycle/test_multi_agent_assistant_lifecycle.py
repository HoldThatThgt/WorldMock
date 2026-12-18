"""@brief 多人物个人助手真 HTTP 生命周期、在途跨城锚定、跨午夜多轮对话、双子会话乱序确定性与录音零偏差重放系统测试。"""

from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timedelta
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import shutil
import threading
from typing import Any

import pytest
import tomlkit

from scripts import recorded_response_run
from tests.frozen_inputs import fixture_metadata
from tests.integration.runtime_fixtures import current_run_identity
from tests.life.conftest import main_arguments
from tests.life.environment_inputs import catalog_rows, write_catalog_rows
from worldmock import cli
from worldmock.agents.life_agent import person_inputs
from worldmock.agents.prompt.life_prompt import user_layer
from worldmock.agents.prompt.tool_groups import expand_tool_layer
from worldmock.configuration.inputs.environment import load_environment
from worldmock.configuration.model.model_registry import ModelRegistry
from worldmock.foundation.serialization import canonical_json
from worldmock.recording_engine.storage.store import FootprintStore
from worldmock.runtime.lifecycle.run_host import RunHost
from worldmock.state.interaction.actions import ASSISTANT_TOOL, SEARCH_TOOL
from worldmock.state.world.kinds import ActivityKind

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MULTI_AGENT_ENV_ROOT = PROJECT_ROOT / "tests" / "fixtures" / "multi-agent-environment"
_API_KEY = ("WORLDMOCK_TEST_API_KEY", "test-only-key")
_ALL_TEST_MODELS = (
    "test-model",
    "test-search-model",
    "test-gpt-assistant",
    "test-claude-assistant",
)


def _tool_completion(name: str, arguments: dict[str, Any], call_id: str, *, model: str) -> dict[str, Any]:
    """@brief 构造标准 OpenAI 聊天补全单工具调用响应载荷。"""
    return {
        "id": f"chatcmpl-{call_id}",
        "object": "chat.completion",
        "created": 1767571200,
        "model": model,
        "choices": [{
            "index": 0,
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": "",
                "reasoning_content": "结合处境与核验事实作答。",
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
                }],
            },
        }],
        "usage": {"prompt_tokens": 120, "completion_tokens": 20, "total_tokens": 140},
    }


def _start_http_server(answer_fn) -> ThreadingHTTPServer:
    """@brief 启动同时服务四个测试模型元数据与聊天补全接口的本地多线程 HTTP 服务器。"""
    class Handler(BaseHTTPRequestHandler):
        def _send_bytes(self, code: int, raw: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            data = [
                {"id": mid, "object": "model", "context_window": 524288, "max_output_tokens": 32768}
                for mid in _ALL_TEST_MODELS
            ]
            self._send_bytes(200, json.dumps({"object": "list", "data": data}).encode("utf-8"))

        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            body = json.loads(self.rfile.read(length))
            code, payload = answer_fn(body)
            self._send_bytes(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        def log_message(self, *args) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _prepare_env_copy(
    dest: Path,
    port: int | None,
    *,
    start_iso: str | None = None,
    hours: int = 1,
    reconsideration_seconds: int | None = None,
    single_agent: bool = False,
    with_city_b: bool = False,
) -> Path:
    """@brief 复制多智能体环境并按需配置本地 HTTP 端口、跨城地图、跨午夜时间窗或单人模式。"""
    shutil.copytree(MULTI_AGENT_ENV_ROOT, dest)
    if single_agent:
        (dest / "personas" / "persona_2.toml").unlink()
    if with_city_b:
        locs = catalog_rows(dest, "location.jsonl")
        locs.extend([
            {"app_ids": [], "city_id": "city-b", "kind": "b_bakery", "location_id": "b-bakery",
             "name": "乙城糕点铺", "rating": 4.6},
            {"app_ids": [], "city_id": "city-b", "kind": "plaza", "location_id": "b-plaza",
             "name": "乙城广场", "sleepable": True},
        ])
        write_catalog_rows(dest, "location.jsonl", sorted(locs, key=lambda r: r["location_id"]))
        goods = catalog_rows(dest, "merchant-catalog.jsonl")
        goods.append({
            "category": "snack", "goods_id": "b-osmanthus-cake", "name": "乙城桂花糕",
            "price_fen": 1800, "store_kinds": ["b_bakery"],
        })
        write_catalog_rows(dest, "merchant-catalog.jsonl", sorted(goods, key=lambda r: r["goods_id"]))
        write_catalog_rows(dest, "map.jsonl", [
            {"a": "b-plaza", "b": "home", "length_m": 6000, "travel_method_ids": ["driving"]},
        ])

    cfg_path = dest / "config.toml"
    doc = tomlkit.parse(cfg_path.read_text(encoding="utf-8"))
    if start_iso is not None:
        doc["start_time"] = datetime.fromisoformat(start_iso)
    doc["stop_time"] = doc["start_time"] + timedelta(hours=hours)
    if reconsideration_seconds is not None:
        doc["reconsideration_interval_seconds"] = reconsideration_seconds
    if single_agent and "2" in doc["model_routing"].get("agent_overrides", {}):
        del doc["model_routing"]["agent_overrides"]["2"]
    if port is not None:
        for profile in doc["models"].values():
            profile["base_url"] = f"http://127.0.0.1:{port}/v1"
            profile["metadata_url"] = f"http://127.0.0.1:{port}/v1/models"
    cfg_path.write_text(tomlkit.dumps(doc), encoding="utf-8", newline="\n")
    return dest


def _agent_id_from_messages(messages: list[dict[str, Any]]) -> int:
    """@brief 从首条 user 消息的人设姓名区分人物 1（林舟）与人物 2（陈默）。"""
    first_user = next(m["content"] for m in messages if m["role"] == "user")
    return 1 if "林舟" in first_user else 2


def _current_activity_phases(request: dict[str, Any]) -> tuple[dict[str, str], dict[str, Any], list[dict[str, Any]]]:
    """@brief 折算日会话最新活动阶段映射、最新门禁状态与最近一次边界结算后的消息尾巴。"""
    messages = request["messages"]
    user_idx = max(i for i, m in enumerate(messages) if m["role"] == "user")
    tool_layer = expand_tool_layer(user_layer(json.loads(messages[user_idx]["content"]), "工具层"))
    phases = {row["name"]: row["phase"] for row in tool_layer["targets"] if row.get("kind") == "activity"}
    gate = dict(tool_layer["gate"])
    boundary_idx = user_idx
    for idx in range(user_idx + 1, len(messages)):
        msg = messages[idx]
        if msg.get("role") != "tool":
            continue
        payload = json.loads(msg["content"])
        tool_changes = payload.get("changes", {}).get("工具层", {})
        if "gate" in tool_changes:
            gate = dict(tool_changes["gate"])
        deltas = tool_changes.get("group_deltas", {})
        for row in deltas.get("removed", ()):
            if row.get("kind") == "activity":
                phases.pop(row["name"], None)
        for key in ("added", "updated"):
            for row in deltas.get(key, ()):
                if row.get("kind") == "activity":
                    phases[row["name"]] = row["phase"]
        if payload.get("result", {}).get("status") == "settled" or "assistant" in payload or "search" in payload:
            boundary_idx = idx
    return phases, gate, messages[boundary_idx + 1:]


def _digest_answer_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """@brief 按日回顾用户消息生成合法的 submit_memory_digest 参数。"""
    out: dict[str, Any] = {}
    for cn_name, en_key in (("饮食", "food"), ("工作", "work"), ("生活", "life")):
        rows = payload.get(cn_name) or []
        out[en_key] = (
            {"text": "这一天的经历与咨询都记下了。", "refs": [row["编号"] for row in rows]}
            if rows else None
        )
    return out


def _filter_answer_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """@brief 按内容过滤用户消息生成确定性 submit_content_filter 参数。"""
    candidates = payload.get("candidates") or []
    if not candidates:
        return {"selected_ids": [], "mode": "empty", "reason": "No suitable content."}
    if payload.get("channel") == "app_push":
        return {"selected_ids": [candidates[0]["content_id"]], "mode": "push", "reason": "Push candidate."}
    if payload.get("intent") is not None:
        return {"selected_ids": [candidates[0]["content_id"]], "mode": "single", "reason": "Intent match."}
    return {"selected_ids": [item["content_id"] for item in candidates[:min(3, len(candidates))]],
            "mode": "browse", "reason": "Browse selection."}


class _MultiAgentAssistantHttpBackend:
    """@brief 驱动双人物真 HTTP 并发路由、停留+在途跨城咨询、跨午夜追问与显式重开对话的状态机后端。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.assistant_user_payloads: list[tuple[str, dict[str, Any]]] = []
        self.transit_goods_names: list[str] = []
        self.digest_prompts: list[str] = []
        self.a1_stage = 0
        self.a2_asked_claude = False

    def answer(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        tools = [t["function"]["name"] for t in body.get("tools", [])]
        model = body["model"]
        with self.lock:
            if "submit_day_plan" in tools:
                return 200, _tool_completion("submit_day_plan", {"goals": []}, "plan-call", model=model)
            if "submit_content_filter" in tools:
                payload = json.loads(body["messages"][1]["content"])
                return 200, _tool_completion(
                    "submit_content_filter", _filter_answer_from_payload(payload), "filter-call", model=model,
                )
            if "submit_memory_digest" in tools:
                self.digest_prompts.append(body["messages"][0]["content"])
                user_payload = json.loads(body["messages"][1]["content"])
                return 200, _tool_completion(
                    "submit_memory_digest", _digest_answer_from_payload(user_payload), "digest-call", model=model,
                )
            if "submit_assistant_reply" in tools:
                return 200, self._handle_assistant_subsession(body)
            return 200, self._handle_life_action(body)

    def _handle_assistant_subsession(self, body: dict[str, Any]) -> dict[str, Any]:
        model = body["model"]
        messages = body["messages"]
        user_payload = json.loads(messages[1]["content"])
        if len(messages) == 2:
            self.assistant_user_payloads.append((model, copy.deepcopy(user_payload)))
            # 在途第二轮咨询时，先调用 search_goods 核验目的地城市乙城桂花糕可见而原城门店商品隔离。
            if user_payload["app_name"] == "ChatGPT" and user_payload["thread_turn"] == 2:
                return _tool_completion("search_goods", {
                    "keywords": ["桂花糕", "牛肉面"], "category": None, "app": None, "store": None,
                    "max_price_yuan": None, "open_only": False, "limit": 10, "offset": 0,
                }, "gpt-transit-search", model=model)
            if user_payload["app_name"] == "ChatGPT" and user_payload["thread_turn"] == 1 and not user_payload["prior_turns"]:
                if "重开新话题" in user_payload["prompt"]:
                    return _tool_completion("submit_assistant_reply", {
                        "reply": "已开启全新对话，祝早安。",
                        "referenced_goods_ids": [],
                        "referenced_place_ids": [],
                    }, "gpt-reset-reply", model=model)
                return _tool_completion("submit_assistant_reply", {
                    "reply": "出发前建议备一杯柠檬茶。",
                    "referenced_goods_ids": ["lemon-tea"],
                    "referenced_place_ids": ["cafe"],
                }, "gpt-turn1-reply", model=model)
            if user_payload["app_name"] == "ChatGPT" and user_payload["thread_turn"] == 3:
                return _tool_completion("submit_assistant_reply", {
                    "reply": "跨过零点仍记得你今晚的柠檬茶与乙城桂花糕咨询。",
                    "referenced_goods_ids": ["b-osmanthus-cake"],
                    "referenced_place_ids": ["b-bakery"],
                }, "gpt-turn3-reply", model=model)
            return _tool_completion("submit_assistant_reply", {
                "reply": "Claude 建议今晚早点休息。",
                "referenced_goods_ids": [],
                "referenced_place_ids": ["home"],
            }, "claude-reply", model=model)

        # 第二步：读取在途 search_goods 返回并提交乙城桂花糕推荐。
        search_res = json.loads(messages[-1]["content"])
        self.transit_goods_names = [item["name"] for item in search_res["items"]]
        return _tool_completion("submit_assistant_reply", {
            "reply": "抵达乙城后可去乙城糕点铺买乙城桂花糕。",
            "referenced_goods_ids": ["b-osmanthus-cake"],
            "referenced_place_ids": ["b-bakery"],
        }, "gpt-transit-submit", model=model)

    def _handle_life_action(self, body: dict[str, Any]) -> dict[str, Any]:
        model = body["model"]
        agent_id = _agent_id_from_messages(body["messages"])
        phases, gate, tail = _current_activity_phases(body)
        called_in_tail = {
            tc["function"]["name"]
            for m in tail if m.get("role") == "assistant"
            for tc in m.get("tool_calls", ())
        }
        pending = [name for name, ph in phases.items() if ph == "刚结束"]
        if pending and "conclude_activity" not in called_in_tail:
            return _tool_completion("conclude_activity", {
                "items": [{"activity_name": name, "summary": "收尾完成。", "memories": [], "views": []}
                          for name in pending],
                "errands": [],
            }, f"c-end-a{agent_id}-{self.a1_stage}", model=model)
        if gate.get("side_slot_busy"):
            return _tool_completion(
                "continue_activity",
                {"reason": "继续等待个人助手回复"},
                f"c-wait-asst-a{agent_id}-{self.a1_stage}",
                model=model,
            )

        if agent_id == 2:
            if not self.a2_asked_claude:
                self.a2_asked_claude = True
                return _tool_completion(ASSISTANT_TOOL, {
                    "app": "Claude", "prompt": "今晚怎么安排休息更好", "new_chat": True,
                }, "a2-ask-claude", model=model)
            return _tool_completion("start_main_activity", main_arguments("sleep", "120"),
                                    "a2-sleep", model=model)

        # 人物 1 状态机：
        # stage 0: 在家首次咨询 ChatGPT (new_chat=True, turn 1)
        # stage 1: 恢复后驾车前往乙城广场
        # stage 2: 在途重估唤醒时追问 ChatGPT (new_chat=False, turn 2 -> 锚定乙城)
        # stage 3: 在途恢复后 continue_activity 直到抵达乙城广场，抵达收尾后睡到跨过 00:00（约 35 分钟）
        # stage 4: 00:00 之后追问 ChatGPT (new_chat=False, turn 3 -> 跨日保留会话历史)
        # stage 5: 恢复后显式重开 ChatGPT (new_chat=True, turn 1 -> 清空历史并换新 thread_id)
        # stage 6+: 恢复后入睡直到运行截止
        if self.a1_stage == 0:
            self.a1_stage = 1
            return _tool_completion(ASSISTANT_TOOL, {
                "app": "ChatGPT", "prompt": "出发前喝点什么好", "new_chat": True,
            }, "a1-ask-1", model=model)
        if self.a1_stage == 1:
            self.a1_stage = 2
            return _tool_completion("start_main_activity", main_arguments("travel", "乙城广场", "驾车"),
                                    "a1-drive-b", model=model)
        if self.a1_stage == 2 and gate.get("in_transit"):
            self.a1_stage = 3
            return _tool_completion(ASSISTANT_TOOL, {
                "app": "ChatGPT", "prompt": "快到乙城了有什么点心推荐", "new_chat": False,
            }, "a1-ask-2-transit", model=model)
        if self.a1_stage == 3:
            if gate.get("in_transit"):
                return _tool_completion("continue_activity", {"reason": "继续驾车前往乙城广场"},
                                        "a1-cont-drive", model=model)
            self.a1_stage = 4
            return _tool_completion("start_main_activity", main_arguments("sleep", "45"),
                                    "a1-nap-midnight", model=model)
        if self.a1_stage == 4:
            self.a1_stage = 5
            return _tool_completion(ASSISTANT_TOOL, {
                "app": "ChatGPT", "prompt": "零点后帮我回顾今晚聊过的饮品和点心", "new_chat": False,
            }, "a1-ask-3-post-midnight", model=model)
        if self.a1_stage == 5:
            self.a1_stage = 6
            return _tool_completion(ASSISTANT_TOOL, {
                "app": "ChatGPT", "prompt": "重开新话题问候早安", "new_chat": True,
            }, "a1-ask-4-reset", model=model)
        return _tool_completion("start_main_activity", main_arguments("sleep", "60"),
                                f"a1-final-sleep-{self.a1_stage}", model=model)


def test_multi_agent_http_routing_in_transit_anchoring_cross_midnight_thread_and_reset(
    tmp_path: Path, monkeypatch,
) -> None:
    """@brief 真 HTTP 双人运行：ChatGPT/Claude 分流路由、在途目的地城市锚定、跨午夜保留会话与 new_chat=True 重置。"""
    monkeypatch.setenv(*_API_KEY)
    backend = _MultiAgentAssistantHttpBackend()
    server = _start_http_server(backend.answer)
    try:
        # 23:00 至次日 01:00 两小时整点窗口，重估间隔 180 秒以便在驾车途中唤醒人物 1 发起在途咨询。
        env_dir = _prepare_env_copy(
            tmp_path / "env",
            server.server_port,
            start_iso="2026-01-05T23:00:00+08:00",
            hours=2,
            reconsideration_seconds=180,
            with_city_b=True,
        )
        run_dir = tmp_path / "run"
        rc = cli.main(["run", "--environment", str(env_dir), "--output", str(run_dir)])
        assert rc == 0

        # 核对模型分流：ChatGPT 全部落到 test-gpt-assistant，Claude 全部落到 test-claude-assistant。
        gpt_calls = [p for m, p in backend.assistant_user_payloads if m == "test-gpt-assistant"]
        claude_calls = [p for m, p in backend.assistant_user_payloads if m == "test-claude-assistant"]
        assert len(gpt_calls) == 4 and all(p["app_name"] == "ChatGPT" for p in gpt_calls)
        assert len(claude_calls) == 1 and claude_calls[0]["app_name"] == "Claude"

        # 第 1 轮（停留在家）-> 第 2 轮（驾车前往乙城途中）：验证在途标记与目的地城市商品隔离。
        assert gpt_calls[0]["thread_turn"] == 1 and gpt_calls[0]["environment"]["position"]["mode"] == "stay"
        assert gpt_calls[1]["thread_turn"] == 2 and gpt_calls[1]["new_chat"] is False
        assert gpt_calls[1]["environment"]["position"]["mode"] == "transit"
        assert gpt_calls[1]["environment"]["position"]["destination"] == "乙城广场"
        assert len(gpt_calls[1]["prior_turns"]) == 1
        assert backend.transit_goods_names == ["乙城桂花糕"]

        # 第 3 轮（跨过 00:00 零点之后）：日会话已重置，但 ChatGPT 会话历史仍保留前 2 轮！
        assert gpt_calls[2]["thread_turn"] == 3 and gpt_calls[2]["new_chat"] is False
        assert gpt_calls[2]["environment"]["local_date"] == "2026-01-06"
        assert len(gpt_calls[2]["prior_turns"]) == 2
        assert [t["turn"] for t in gpt_calls[2]["prior_turns"]] == [1, 2]

        # 第 4 轮（new_chat=True 显式重开）：轮次归 1、prior_turns 清空，终态 thread_id 更新为新会话且 turn_count==1。
        assert gpt_calls[3]["thread_turn"] == 1 and gpt_calls[3]["new_chat"] is True
        assert gpt_calls[3]["prior_turns"] == []
        assert backend.digest_prompts and all("当时咨询" in p for p in backend.digest_prompts)

        store = FootprintStore(run_dir)
        try:
            final_thread = store.state["agents"]["1"]["assistant_threads"]["chatgpt"]
            assert final_thread["turn_count"] == 1
            assert len(final_thread["turns"]) == 1
            assert final_thread["turns"][0]["reply"] == "已开启全新对话，祝早安。"
            assistant_acts = [
                ev.data["activity"] for ev in store.iter_events(store.last_event_seq)
                if ev.event_type == "action_accepted"
                and ev.data.get("activity", {}).get("kind") == "assistant"
                and ev.agent_id == 1
            ]
            assert len(assistant_acts) == 4
            assert assistant_acts[0]["data"]["thread_id"] == assistant_acts[1]["data"]["thread_id"]
            assert assistant_acts[1]["data"]["thread_id"] == assistant_acts[2]["data"]["thread_id"]
            assert assistant_acts[3]["data"]["thread_id"] != assistant_acts[0]["data"]["thread_id"]
        finally:
            store.close()
    finally:
        server.shutdown()
        server.server_close()


def _mask_uuids(value: Any) -> Any:
    """@brief 归一化随机 32 位十六进制事件 UUID，保留全部确定性业务字段。"""
    if isinstance(value, str):
        return re.sub(r"\b[0-9a-f]{32}\b", "<uuid>", value)
    if isinstance(value, dict):
        return {k: _mask_uuids(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_uuids(v) for v in value]
    return value


async def _run_simultaneous_subsessions(tmp_path: Path, label: str, delays: dict[str, float], monkeypatch) -> dict:
    """@brief 构造双助手同秒并发到期及搜索与个人助手同秒同时到期的屏障场景，注入指定异步网络延迟。"""
    env_dir = _prepare_env_copy(tmp_path / f"env-{label}", None, hours=1)
    loaded = load_environment(env_dir, metadata_loader=fixture_metadata)

    # 固定搜索与个人助手耗时同为 120 秒，确保同轮发起的子会话在同一模拟时刻同时进入屏障。
    import worldmock.simulation_engine.activities.assistant.assistant_activity as asst_act_mod
    import worldmock.simulation_engine.activities.search.search_activity as srch_act_mod
    monkeypatch.setattr(asst_act_mod, "assistant_seconds", lambda _rs, _aid: 120)
    monkeypatch.setattr(srch_act_mod, "search_seconds", lambda _rs, _aid: 120)

    completion_log: list[str] = []
    turn_counts = {1: 0, 2: 0}

    class _Client:
        def __init__(self, model_name: str) -> None:
            self._model = model_name

        async def call(self, request: dict[str, Any]):
            from tests.system.lifecycle.test_multi_agent_search_lifecycle import _as_model_response

            tools = [t["function"]["name"] for t in request.get("tools", [])]
            if "submit_day_plan" in tools:
                return _as_model_response(_tool_completion("submit_day_plan", {"goals": []}, "p", model=self._model))
            if "submit_content_filter" in tools:
                payload = json.loads(request["messages"][1]["content"])
                return _as_model_response(_tool_completion(
                    "submit_content_filter", _filter_answer_from_payload(payload), "cf", model=self._model,
                ))
            if "submit_search_results" in tools:
                await asyncio.sleep(delays["search"])
                completion_log.append("search")
                return _as_model_response(_tool_completion("submit_search_results", {
                    "goods_ids": ["lemon-tea"], "place_ids": [], "summary": "查到柠檬茶",
                }, "s-done", model=self._model))
            if "submit_assistant_reply" in tools:
                user_payload = json.loads(request["messages"][1]["content"])
                app_key = "chatgpt" if user_payload["app_name"] == "ChatGPT" else "claude"
                await asyncio.sleep(delays[app_key])
                completion_log.append(app_key)
                return _as_model_response(_tool_completion("submit_assistant_reply", {
                    "reply": "推荐三杯咖啡的柠檬茶。",
                    "referenced_goods_ids": ["lemon-tea"],
                    "referenced_place_ids": ["cafe"],
                }, f"a-done-{app_key}-{user_payload['thread_turn']}", model=self._model))

            aid = _agent_id_from_messages(request["messages"])
            idx = turn_counts[aid]
            turn_counts[aid] += 1
            if idx == 0:
                if aid == 1:
                    return _as_model_response(_tool_completion(ASSISTANT_TOOL, {
                        "app": "ChatGPT", "prompt": "推荐饮品", "new_chat": True,
                    }, "a1-ask-1", model=self._model))
                return _as_model_response(_tool_completion(ASSISTANT_TOOL, {
                    "app": "Claude", "prompt": "早上怎么安排", "new_chat": True,
                }, "a2-ask-1", model=self._model))
            if idx == 1:
                if aid == 1:
                    return _as_model_response(_tool_completion(ASSISTANT_TOOL, {
                        "app": "ChatGPT", "prompt": "继续追问营业时间", "new_chat": False,
                    }, "a1-ask-2", model=self._model))
                return _as_model_response(_tool_completion(SEARCH_TOOL, {
                    "query": "柠檬茶", "prefer": "美团",
                }, "a2-search", model=self._model))
            phases, _, tail = _current_activity_phases(request)
            called = {tc["function"]["name"] for m in tail if m.get("role") == "assistant"
                      for tc in m.get("tool_calls", ())}
            pending = [name for name, ph in phases.items() if ph == "刚结束"]
            if pending and "conclude_activity" not in called:
                return _as_model_response(_tool_completion("conclude_activity", {
                    "items": [{"activity_name": n, "summary": "收尾完成。", "memories": [], "views": []}
                              for n in pending],
                    "errands": [],
                }, f"conclude-{aid}-{idx}", model=self._model))
            return _as_model_response(_tool_completion(
                "start_main_activity", main_arguments("sleep", "45"), f"sleep-{aid}-{idx}", model=self._model,
            ))

        async def close(self) -> None:
            return None

    reg = ModelRegistry(loaded.config, loaded.model_metadata, client_factory=lambda prof: _Client(prof.requested_model))
    agents = {p.agent_id: person_inputs(p, has_assistant=True) for p in loaded.personas}
    run_dir = tmp_path / f"run-{label}"
    host = RunHost(run_dir, loaded, reg, agents, {1: (), 2: ()})
    await host.start_new(current_run_identity(loaded, "sim-due-run"), {"input_warnings": []})
    try:
        await host.run()
        store = host.engine.context.store
        events_norm = [
            (
                ev.event_seq, ev.event_type, ev.agent_id, ev.wakeup_id, ev.action_id, ev.activity_id,
                ev.occurred_at, ev.state_version_before, ev.state_version_after,
                ev.data.get("purpose") if ev.event_type in {"model_request", "model_response"} else
                canonical_json(_mask_uuids(ev.data)).decode("utf-8")
                if ev.event_type not in {"checkpoint_created", "observation", "decision_started", "memory_updated"}
                else ev.event_type,
            )
            for ev in store.iter_events(store.last_event_seq)
        ]
        state_digest = hashlib.sha256(canonical_json(_mask_uuids(store.state))).hexdigest()
        return {
            "completion_log": completion_log,
            "events": events_norm,
            "random_state": host.engine.context.state.random_state,
            "state_digest": state_digest,
        }
    finally:
        await host.close()


@pytest.mark.asyncio
async def test_simultaneous_due_searches_and_due_assistants_commit_deterministically_under_inverted_latencies(
    tmp_path: Path, monkeypatch,
) -> None:
    """@brief 同秒并发到期的多助手子会话与搜索子会话在反转网络完成先后时产出完全一致的落库事件序与世界状态。"""
    gpt_first = await _run_simultaneous_subsessions(
        tmp_path, "gpt-first", {"chatgpt": 0.002, "claude": 0.05, "search": 0.02}, monkeypatch,
    )
    claude_first = await _run_simultaneous_subsessions(
        tmp_path, "claude-first", {"chatgpt": 0.05, "claude": 0.002, "search": 0.02}, monkeypatch,
    )
    assert gpt_first["completion_log"] == ["chatgpt", "claude", "search", "chatgpt"]
    assert claude_first["completion_log"] == ["claude", "chatgpt", "search", "chatgpt"]
    assert gpt_first["events"] == claude_first["events"]
    assert gpt_first["random_state"] == claude_first["random_state"]
    assert gpt_first["state_digest"] == claude_first["state_digest"]
    # 验证同刻同时有搜索与个人助手到期时固定先 complete_searches（search_session）再 complete_assistants（assistant_session）。
    purposes = [row[9] for row in gpt_first["events"] if row[1] == "model_request" and row[9] in {
        "search_session", "assistant_session",
    }]
    assert purposes == ["assistant_session", "assistant_session", "search_session", "assistant_session"]


class _ReplayableChainBackend:
    """@brief 支撑父运行落盘个人助手会话 -> 计划内中断 -> worldmock resume 延续多轮追问 -> recorded_response_run 重放。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.fail_on_second_wakeup = True
        self.action_turn = 0
        self.resumed_prior_turns: list[dict[str, Any]] = []

    def answer(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        tools = [t["function"]["name"] for t in body.get("tools", [])]
        model = body["model"]
        with self.lock:
            if "submit_day_plan" in tools:
                return 200, _tool_completion("submit_day_plan", {"goals": []}, "plan-1", model=model)
            if "submit_content_filter" in tools:
                payload = json.loads(body["messages"][1]["content"])
                return 200, _tool_completion(
                    "submit_content_filter", _filter_answer_from_payload(payload), "cf-1", model=model,
                )
            if "submit_search_results" in tools:
                return 200, _tool_completion("submit_search_results", {
                    "goods_ids": ["lemon-tea"], "place_ids": ["cafe"], "summary": "三杯咖啡柠檬茶可买。",
                }, "srch-1", model=model)
            if "submit_assistant_reply" in tools:
                user_payload = json.loads(body["messages"][1]["content"])
                if user_payload["app_name"] == "ChatGPT" and user_payload["thread_turn"] == 1:
                    return 200, _tool_completion("submit_assistant_reply", {
                        "reply": "早上好，今天可以先在家里测试休息再喝杯柠檬茶。",
                        "referenced_goods_ids": ["lemon-tea"],
                        "referenced_place_ids": ["cafe"],
                    }, "gpt-r1", model=model)
                if user_payload["app_name"] == "ChatGPT" and user_payload["thread_turn"] == 2:
                    self.resumed_prior_turns = list(user_payload["prior_turns"])
                    return 200, _tool_completion("submit_assistant_reply", {
                        "reply": "追问收到，三杯咖啡就在本城，随时可以下单。",
                        "referenced_goods_ids": ["lemon-tea"],
                        "referenced_place_ids": ["cafe"],
                    }, "gpt-r2", model=model)
                return 200, _tool_completion("submit_assistant_reply", {
                    "reply": "Claude 已帮你核对日程，安心入睡即可。",
                    "referenced_goods_ids": [],
                    "referenced_place_ids": ["home"],
                }, "claude-r1", model=model)

            # 主决策循环：
            # 第 1 轮：调 ask_assistant(ChatGPT, new_chat=True) 挂起
            # 第 2 轮（恢复）：开始 15 分钟「测试休息」以落地带 assistant_threads 的检查点
            # 第 3 轮（测试休息结束唤醒）：父运行在此处返回 HTTP 400 模拟中断；resume 子运行从上一检查点继续，先收尾测试休息再追问 ChatGPT(new_chat=False)
            # 第 4 轮（追问恢复）：调 ask_assistant(Claude, new_chat=True)
            # 第 5 轮（Claude 恢复）：调 search_world
            # 第 6 轮（搜索恢复）：睡 45 分钟直至一小时窗口正常结束
            phases, _, tail = _current_activity_phases(body)
            called = {tc["function"]["name"] for m in tail if m.get("role") == "assistant"
                      for tc in m.get("tool_calls", ())}
            pending = [name for name, ph in phases.items() if ph == "刚结束"]
            if pending and self.fail_on_second_wakeup:
                return 400, {"error": {"type": "invalid_request_error", "code": "planned_stop", "message": "stop"}}
            if pending and "conclude_activity" not in called:
                return 200, _tool_completion("conclude_activity", {
                    "items": [{"activity_name": n, "summary": "做完了。", "memories": [], "views": []}
                              for n in pending],
                    "errands": [],
                }, "c-conclude", model=model)

            self.action_turn += 1
            if self.action_turn == 1:
                return 200, _tool_completion(ASSISTANT_TOOL, {
                    "app": "ChatGPT", "prompt": "早上先做什么好", "new_chat": True,
                }, "act-1-gpt1", model=model)
            if self.action_turn == 2:
                return 200, _tool_completion(
                    "start_main_activity", main_arguments("interact", "家", "测试休息"), "act-2-rest", model=model,
                )
            if self.action_turn == 3:
                return 200, _tool_completion(ASSISTANT_TOOL, {
                    "app": "ChatGPT", "prompt": "刚才说的柠檬茶现在方便买吗", "new_chat": False,
                }, "act-3-gpt2", model=model)
            if self.action_turn == 4:
                return 200, _tool_completion(ASSISTANT_TOOL, {
                    "app": "Claude", "prompt": "帮我确认接下来能不能睡一觉", "new_chat": True,
                }, "act-4-claude", model=model)
            if self.action_turn == 5:
                return 200, _tool_completion(SEARCH_TOOL, {
                    "query": "柠檬茶", "prefer": "美团",
                }, "act-5-search", model=model)
            return 200, _tool_completion(
                "start_main_activity", main_arguments("sleep", "45"), f"act-sleep-{self.action_turn}", model=model,
            )


def test_checkpoint_resume_preserves_assistant_threads_and_recorded_response_run_replays_zero_divergence(
    tmp_path: Path, monkeypatch,
) -> None:
    """@brief worldmock resume 完整恢复 assistant_threads 延续追问，且 recorded_response_run 双段回放达成 zero_divergence。"""
    monkeypatch.setenv(*_API_KEY)
    backend = _ReplayableChainBackend()
    server = _start_http_server(backend.answer)
    try:
        env_dir = _prepare_env_copy(tmp_path / "env", server.server_port, hours=1, single_agent=True)
        parent_dir = tmp_path / "parent-run"
        # 父运行在完成首轮 ChatGPT 咨询与测试休息推进后收到计划内 400 中断退出（返回码 1）。
        rc_parent = cli.main(["run", "--environment", str(env_dir), "--output", str(parent_dir)])
        assert rc_parent == 1

        p_store = FootprintStore(parent_dir)
        try:
            cp_events = [ev for ev in p_store.iter_events(p_store.last_event_seq)
                         if ev.event_type == "checkpoint_created"]
            last_cp = p_store.get_checkpoint(cp_events[-1].data["checkpoint_id"])
            saved_threads = last_cp.state["agents"]["1"]["assistant_threads"]
            assert "chatgpt" in saved_threads and saved_threads["chatgpt"]["turn_count"] == 1
        finally:
            p_store.close()

        # 放行后续请求，执行 worldmock resume 从父检查点恢复，延续第 2 轮 ChatGPT 追问、Claude 咨询与搜索直至截止。
        backend.fail_on_second_wakeup = False
        resumed_dir = tmp_path / "resumed-run"
        rc_resume = cli.main([
            "resume", "--environment", str(env_dir), "--parent", str(parent_dir),
            "--checkpoint", last_cp.checkpoint_id, "--output", str(resumed_dir),
        ])
        assert rc_resume == 0
        assert len(backend.resumed_prior_turns) == 1
        assert backend.resumed_prior_turns[0]["prompt"] == "早上先做什么好"
        assert backend.resumed_prior_turns[0]["referenced_goods"] == ["柠檬茶"]

        # 使用 scripts/recorded_response_run.py 对 [parent_dir, resumed_dir] 双段链执行零偏差重放与导出认证。
        replay_work = tmp_path / "recorded-replay"
        rc_replay = recorded_response_run.main([
            "run",
            "--project", str(PROJECT_ROOT),
            "--source", str(parent_dir), str(resumed_dir),
            "--work", str(replay_work),
        ])
        report = json.loads((replay_work / "report.json").read_text(encoding="utf-8"))
        assert rc_replay == 0, json.dumps(report, ensure_ascii=False, indent=2)
        assert report["verdict"] == "zero_divergence"
        assert report["divergences"] == []
        assert report["restarts_reproduced"] == 1
        assert report["export"]["check"] == "passed"

        plan_doc = json.loads((replay_work / "plan.json").read_text(encoding="utf-8"))
        assert set(plan_doc["requested_models"]) == set(_ALL_TEST_MODELS)
    finally:
        server.shutdown()
        server.server_close()
