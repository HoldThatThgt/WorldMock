"""@brief 唤醒目录查询、按需水合因果穿透、双向思考提取与七层请求审计。"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from worldmock.agents.prompt.tool_groups import expand_tool_layer
from tools.run_viewer import indexer, sources, wording_adapter
from tools.run_viewer.models import (
    CacheLayout,
    QueryScope,
    ViewerBadRequestError,
    ViewerNotFoundError,
)
from tools.run_viewer.wording_adapter import ViewerCatalog

#: 生活行动请求系统层固定角色原文。
_LIFE_ROLE = (
    "你是模拟世界中的一个人物，依据人设层选择下一步行动；世界的时间、状态与结算由环境负责。"
)
#: 首个 user 消息按七层合同切片的固定层序。
_USER_LAYERS: tuple[tuple[str, str], ...] = (
    ("persona", "人设层"),
    ("memory", "记忆层"),
    ("todo", "待办层"),
    ("tool", "工具层"),
    ("environment", "环境层"),
    ("progress", "进度层"),
)
#: 块中文标签表。
_BLOCK_LABELS: dict[str, str] = {
    "system": "系统层",
    "tools": "工具定义",
    "message": "完整消息",
    **dict(_USER_LAYERS),
}
#: 工具层下钻动作中文映射。
_ACTION_WORDS: dict[str, Any] = {
    "interact": {"app": "使用", "location": "做"},
    "travel": "出行",
    "sleep": "睡觉",
    "purchase": "购买",
    "search": "搜索",
    "assistant": "咨询",
}
#: 沙盒内即时完成不写 action_requested 事件的只读工具集合。
_SANDBOX_READ_TOOLS = frozenset({"lookup_targets", "search_memory", "recall_task_summary"})


def _try_json(text: Any) -> Any:
    """@brief 尝试解析 JSON 字符串，失败时记录英文日志并返回 None。"""
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except ValueError as error:
        logging.error("Failed to parse JSON payload in wakeup inspector: %s", error)
        return None


def _try_json_silent(text: Any) -> Any:
    """@brief 探测文本是否为 JSON 对象或数组，不可解析时记录调试日志并返回 None。"""
    if not isinstance(text, str) or not text or text[0] not in "{[":
        return None
    try:
        return json.loads(text)
    except ValueError as error:
        logging.error("Payload text starts with JSON delimiter but failed to parse: %s", error)
        return None


def _build_scope_where(scope: QueryScope) -> tuple[str, list[Any]]:
    """@brief 构造 wakeup_sessions 的时间与人物过滤 SQL 条件。"""
    clauses: list[str] = []
    params: list[Any] = []
    if scope.start is not None:
        clauses.append("occurred_at >= ?")
        params.append(int(scope.start))
    if scope.end is not None:
        clauses.append("occurred_at <= ?")
        params.append(int(scope.end))
    if scope.agent_id is not None:
        clauses.append("agent_id = ?")
        params.append(int(scope.agent_id))
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def query_wakeups(
    layout: CacheLayout,
    scope: QueryScope,
    only_anomalies: bool = False,
    cursor: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    """@brief 分页查询视口内唤醒目录，支持仅筛选异常唤醒。"""
    eff_cursor = max(0, int(cursor))
    eff_limit = max(1, min(500, int(limit)))
    where_sql, params = _build_scope_where(scope)
    if only_anomalies:
        anom = "(rejected_count > 0 OR retry_count > 0 OR has_compaction = 1)"
        where_sql = f"{where_sql} AND {anom}" if where_sql else f"WHERE {anom}"
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        total = int(conn.execute(f"SELECT COUNT(*) FROM wakeup_sessions {where_sql}", params).fetchone()[0])
        rows = conn.execute(
            f"SELECT wakeup_id, agent_id, local_date, occurred_at, wake_reasons_json, "
            f"turn_count, rejected_count, retry_count, has_compaction, sub_session_kind "
            f"FROM wakeup_sessions {where_sql} ORDER BY occurred_at ASC, start_seq ASC LIMIT ? OFFSET ?",
            [*params, eff_limit, eff_cursor],
        ).fetchall()
        items = [
            {
                "wakeup_id": r[0], "agent_id": r[1], "local_date": r[2], "occurred_at": r[3],
                "wake_reasons": json.loads(r[4]), "turn_count": r[5], "rejected_count": r[6],
                "retry_count": r[7], "has_compaction": bool(r[8]), "sub_session_kind": r[9],
            }
            for r in rows
        ]
        next_cursor = eff_cursor + len(items) if eff_cursor + len(items) < total else None
        return {"items": items, "next_cursor": next_cursor, "total": total}
    except Exception as error:
        logging.error("Query wakeups failed: %s", error)
        raise
    finally:
        conn.close()


def extract_reasoning_text(msg_or_resp: dict[str, Any]) -> str | None:
    """@brief 从模型响应或对话消息中双向提取非空 reasoning_content 思考正文。"""
    if not isinstance(msg_or_resp, dict):
        return None
    target: Any = msg_or_resp
    if isinstance(target.get("data"), dict) and "response" in target["data"]:
        target = target["data"]["response"]
    if not isinstance(target, dict):
        return None
    choices = target.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        target = choices[0].get("message")
    if not isinstance(target, dict):
        return None
    direct = target.get("reasoning_content")
    if isinstance(direct, str) and direct.strip():
        return direct
    psf = target.get("provider_specific_fields")
    if isinstance(psf, dict):
        nested = psf.get("reasoning_content")
        if isinstance(nested, str) and nested.strip():
            return nested
    return None


def _is_life_system(request: dict[str, Any]) -> bool:
    """@brief 判断请求首条 system 消息是否为生活决策系统层 JSON。"""
    messages = request.get("messages")
    if not isinstance(messages, list) or not messages or not isinstance(messages[0], dict):
        return False
    first = messages[0]
    if first.get("role") != "system" or not isinstance(first.get("content"), str):
        return False
    layer = _try_json_silent(first["content"])
    return isinstance(layer, dict) and layer.get("layer") == "系统层" and layer.get("role") == _LIFE_ROLE


def _classify_request(request: Any, purpose: Any) -> tuple[str, str]:
    """@brief 识别模型请求所属阶段与中文标签。"""
    if purpose == "search_session":
        return "search_session", "搜索子会话"
    if purpose == "assistant_session":
        return "assistant_session", "个人助手子会话"
    if purpose == "content_filter":
        return "content_filter", "内容过滤重抽"
    if isinstance(request, dict) and _is_life_system(request) and isinstance(request.get("tools"), list):
        return "action", "选择动作"
    return "other", f"其他调用·{purpose}" if purpose else "其他调用·未解析"


def _message_text(message: dict[str, Any]) -> str:
    """@brief 构造消息的无损文本表示，含附加字段时序列化整条消息。"""
    only_content = all(k in ("role", "content") for k in message)
    if only_content and isinstance(message.get("content"), str):
        return message["content"]
    return json.dumps(message, ensure_ascii=False)


def _make_block(
    key: str,
    text: str,
    msg_idx: int,
    role: str | None,
    label: str | None = None,
) -> dict[str, Any]:
    """@brief 生成统一口径的请求内容块结构。"""
    block_id = "tools" if key == "tools" else f"message:{msg_idx}:{key}"
    return {
        "id": block_id,
        "key": key,
        "label": label if label is not None else _BLOCK_LABELS.get(key, key),
        "role": role,
        "message_index": msg_idx,
        "text": text,
        "chars": len(text),
        "rule": key,
        "interpretation": "recorded",
    }


def _element_starts(text: str) -> list[int] | None:
    """@brief 计算 JSON 顶层数组各元素的起始字符偏移，非单一顶层数组返回 None。"""
    if not text.startswith("[") or not text.endswith("]"):
        return None
    starts = [0]
    depth, in_str, escaped = 0, False, False
    for idx, ch in enumerate(text):
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0 and idx != len(text) - 1:
                return None
        elif ch == "," and depth == 1:
            starts.append(idx)
    return starts if depth == 0 and not in_str else None


def _split_user_layers(text: str) -> list[tuple[str, str, dict[str, Any]]] | None:
    """@brief 对首个 user 消息执行无损顶层数组切片并校验六层层序。"""
    starts = _element_starts(text)
    if starts is None or len(starts) != len(_USER_LAYERS):
        return None
    layers: list[tuple[str, str, dict[str, Any]]] = []
    for idx, start in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(text)
        raw_end = end if idx + 1 < len(starts) else end - 1
        val = _try_json_silent(text[start + 1:raw_end])
        key, name = _USER_LAYERS[idx]
        if not isinstance(val, dict) or val.get("layer") != name:
            return None
        layers.append((key, text[start:end], val))
    return layers


def _unparsed_block(
    message: dict[str, Any],
    index: int,
    warnings: list[str],
    reason: str,
) -> list[dict[str, Any]]:
    """@brief 记录七层切片降级告警并返回完整原文块。"""
    warnings.append(f"消息 {index + 1} 未解析：{reason}；完整正文已保留。")
    logging.error("Context message %d was not segmented: the seven-layer contract was not matched.", index)
    return [_make_block("message", _message_text(message), index, message.get("role"), "未解析 · 完整消息")]


def _whole_message_block(message: dict[str, Any], index: int, stage: str) -> dict[str, Any]:
    """@brief 将非首条 user 消息包装为完整消息块。"""
    role = message.get("role")
    key = "system" if role == "system" else "message"
    label = _BLOCK_LABELS["system"] if role == "system" else f"{role or '未知角色'} · 完整消息"
    block = _make_block(key, _message_text(message), index, role, label)
    if stage in ("search_session", "assistant_session", "content_filter"):
        block["rule"] = stage if index == 0 else "message"
    elif stage != "action" or (role == "system" and index != 0):
        block["rule"] = None
    if role == "system" and block["rule"] is None:
        block["label"] = "系统消息"
    return block


def _parse_single_message(
    message: dict[str, Any],
    index: int,
    ctx: tuple[int, str, list[str]],
) -> list[dict[str, Any]]:
    """@brief 解析单条消息为七层切片或完整原文块。"""
    first_user, stage, warnings = ctx
    if index != first_user or stage in ("search_session", "assistant_session", "content_filter"):
        return [_whole_message_block(message, index, stage)]
    if stage == "other":
        blocks = _unparsed_block(message, index, warnings, "不属于七层行动请求")
        blocks[0]["rule"] = None
        return blocks
    has_extra = any(k not in ("role", "content") for k in message)
    if not isinstance(message.get("content"), str) or has_extra:
        return _unparsed_block(message, index, warnings, "消息含结构化内容或附加字段")
    layers = _split_user_layers(message["content"])
    if layers is None:
        return _unparsed_block(message, index, warnings, "顶层数组无法无损切片、某层不可解析或层序不符")
    return [
        {**_make_block(key, slice_text, index, message.get("role")), "interpretation": "layer", "value": val}
        for key, slice_text, val in layers
    ]


def _action_word(action: Any, kind: Any) -> str:
    """@brief 取动作在特定目标类别下的中文名称。"""
    word = _ACTION_WORDS.get(str(action))
    if word is None:
        return str(action)
    if isinstance(word, str):
        return word
    return word.get(str(kind), str(action))


def _availability_text(row: dict[str, Any]) -> str:
    """@brief 格式化动作或工具的可用性短语。"""
    return "可用" if row.get("available") else f"不可用：{row.get('reason') or ''}"


def _tool_drill_items(layer: dict[str, Any]) -> list[dict[str, Any]]:
    """@brief 生成工具层门禁与逐目标下钻条目，紧凑分组形态先调用 expand_tool_layer 展开。"""
    items: list[dict[str, Any]] = []
    if isinstance(layer.get("gate"), dict):
        items.append({"block_key": "tool", "label": "工具层门禁 · gate",
                      "text": json.dumps(layer["gate"], ensure_ascii=False, indent=2)})
    expanded = layer
    if "groups" in layer and "targets" not in layer:
        try:
            expanded = expand_tool_layer(layer)
        except Exception as error:
            logging.error("Failed to expand compact tool layer: %s", error)
            return items
    for target in expanded.get("targets", ()):
        t_name, t_kind = target.get("name", ""), target.get("kind", "")
        items.append({"block_key": "tool", "label": f"{t_name}（{t_kind}）",
                      "text": json.dumps(target, ensure_ascii=False, indent=2)})
        for act in target.get("actions", ()):
            word = _action_word(act.get("action"), t_kind)
            named = word if act.get("detail") is None else f"{word} · {act['detail']}"
            items.append({"block_key": "tool", "label": f"{t_name} · {named} · {_availability_text(act)}",
                          "text": json.dumps({**target, **act}, ensure_ascii=False, indent=2)})
        for row in target.get("tools", ()):
            items.append({"block_key": "tool",
                          "label": f"{t_name} · {row.get('tool', '')} · {_availability_text(row)}",
                          "text": json.dumps(row, ensure_ascii=False, indent=2)})
    return items


def _progress_drill_items(layer: dict[str, Any]) -> list[dict[str, Any]]:
    """@brief 生成进度层逐条事件记录下钻条目。"""
    items: list[dict[str, Any]] = []
    for rec in layer.get("events", ()):
        if not isinstance(rec, dict):
            continue
        subject = (
            rec.get("tool") or rec.get("sender") or rec.get("subject") or rec.get("order")
            or rec.get("app") or rec.get("topic") or rec.get("goal") or rec.get("errand") or ""
        )
        label = f"{rec.get('occurred_at', '')} · {rec.get('type', '')}" + (f" · {subject}" if subject else "")
        items.append({"block_key": "progress", "label": label,
                      "text": json.dumps(rec, ensure_ascii=False, indent=2)})
    return items


def _build_drill_items(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 提取工具层与进度层结构化下钻条目列表。"""
    items: list[dict[str, Any]] = []
    for block in blocks:
        if block.get("interpretation") != "layer":
            continue
        if block.get("key") == "tool" and isinstance(block.get("value"), dict):
            items.extend(_tool_drill_items(block["value"]))
        elif block.get("key") == "progress" and isinstance(block.get("value"), dict):
            items.extend(_progress_drill_items(block["value"]))
    return items


def parse_request_layers(req_event: dict[str, Any]) -> dict[str, Any]:
    """@brief 按七层合同无损切片模型请求，输出阶段分类、字符统计、切片块与下钻条目。"""
    data = req_event.get("data") if isinstance(req_event.get("data"), dict) else None
    request = data.get("request") if data is not None else req_event
    purpose = data.get("purpose") if data is not None else None
    stage, stage_label = _classify_request(request, purpose)
    warnings: list[str] = []
    blocks: list[dict[str, Any]] = []
    messages = request.get("messages") if isinstance(request, dict) else None
    if not isinstance(messages, list):
        warnings.append("请求没有有效的 messages 数组，归档载荷按原始 JSON 展示。")
        logging.error("Context request messages are missing or invalid.")
        blocks.append(_make_block("message", json.dumps(req_event, ensure_ascii=False), -1, "request", "未解析 · 请求载荷"))
    else:
        first_user = next((i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "user"), -1)
        for idx, msg in enumerate(messages):
            if isinstance(msg, dict):
                blocks.extend(_parse_single_message(msg, idx, (first_user, stage, warnings)))
    if isinstance(request, dict) and "tools" in request:
        tool_block = _make_block("tools", json.dumps(request["tools"], ensure_ascii=False), -1, "tools")
        if stage != "action":
            tool_block["rule"] = None
        blocks.append(tool_block)
    msg_chars = sum(b["chars"] for b in blocks if b["key"] not in ("tools", "reasoning"))
    tool_chars = sum(b["chars"] for b in blocks if b["key"] == "tools")
    return {
        "stage": stage, "stage_label": stage_label, "message_chars": msg_chars,
        "tool_chars": tool_chars, "warnings": warnings, "blocks": blocks,
        "drill_items": _build_drill_items(blocks),
    }


def _block_comparison(before: dict[str, Any] | None, after: dict[str, Any] | None) -> dict[str, Any]:
    """@brief 生成单个内容块的前后对照差量条目。"""
    ref = after if after is not None else before
    assert ref is not None
    if before is not None and after is not None:
        status = "unchanged" if before.get("text") == after.get("text") else "changed"
    else:
        status = "added" if before is None else "removed"
    before_chars = int(before.get("chars", 0)) if before is not None else 0
    after_chars = int(after.get("chars", 0)) if after is not None else 0
    return {
        "id": ref["id"], "key": ref["key"], "label": ref["label"], "status": status,
        "delta": after_chars - before_chars, "before_chars": before_chars,
        "after_chars": after_chars, "before": before, "after": after,
    }


def compare_request_blocks(current: list[dict[str, Any]], previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 按块身份对照前后两次模型请求的七层与消息变化。"""
    prev_map = {b["id"]: b for b in previous}
    cur_ids = {b["id"] for b in current}
    changes = [_block_comparison(prev_map.get(b["id"]), b) for b in current]
    for b in previous:
        if b["id"] not in cur_ids:
            changes.append(_block_comparison(b, None))
    return changes


def _hydrate_wakeup_events(
    conn: sqlite3.Connection,
    layout: CacheLayout,
    wakeup_id: str,
) -> tuple[list[dict[str, Any]], dict[int, str]]:
    """@brief 按需水合当次唤醒及其归属子会话的全部完整事件原文。"""
    aids = [
        r[0] for r in conn.execute(
            "SELECT DISTINCT activity_id FROM model_calls WHERE wakeup_id = ? AND activity_id IS NOT NULL",
            (wakeup_id,),
        )
    ]
    base_sql = (
        "SELECT event_seq, byte_offset, byte_length FROM event_index WHERE wakeup_id = ? "
        "AND event_type IN ('decision_started','observation','environment_event','model_request',"
        "'model_response','action_requested','action_accepted','action_rejected','action_result')"
    )
    rows = conn.execute(f"{base_sql} ORDER BY event_seq ASC", (wakeup_id,)).fetchall()
    seen_seqs = {r[0] for r in rows}
    if aids:
        ph = ",".join("?" for _ in aids)
        extra = conn.execute(
            f"SELECT event_seq, byte_offset, byte_length FROM event_index WHERE activity_id IN ({ph}) "
            "AND event_type IN ('model_request','model_response','action_result','environment_event') "
            "ORDER BY event_seq ASC",
            aids,
        ).fetchall()
        for r in extra:
            if r[0] not in seen_seqs:
                rows.append(r)
                seen_seqs.add(r[0])
        rows.sort(key=lambda item: item[0])
    call_classes = dict(conn.execute("SELECT req_seq, call_class FROM model_calls WHERE wakeup_id = ?", (wakeup_id,)))
    events = [sources.read_raw_event(layout.identity, seq, b_off, b_len) for seq, b_off, b_len in rows]
    return events, call_classes


def _wakeup_neighbors(
    conn: sqlite3.Connection,
    agent_id: int,
    wakeup_id: str,
) -> dict[str, str | None]:
    """@brief 查找同一人物前后常规唤醒与前后异常唤醒标识。"""
    rows = conn.execute(
        "SELECT wakeup_id, rejected_count, retry_count, has_compaction FROM wakeup_sessions "
        "WHERE agent_id = ? ORDER BY occurred_at ASC, start_seq ASC",
        (agent_id,),
    ).fetchall()
    idx = next((i for i, r in enumerate(rows) if r[0] == wakeup_id), -1)
    prev_id = rows[idx - 1][0] if idx > 0 else None
    next_id = rows[idx + 1][0] if 0 <= idx < len(rows) - 1 else None
    prev_anom = next((rows[i][0] for i in range(idx - 1, -1, -1) if any(rows[i][1:])), None)
    next_anom = next((rows[i][0] for i in range(idx + 1, len(rows)) if any(rows[i][1:])), None)
    return {
        "prev_wakeup_id": prev_id, "next_wakeup_id": next_id,
        "prev_anomaly_wakeup_id": prev_anom, "next_anomaly_wakeup_id": next_anom,
    }


def _extract_situation(
    observations: list[dict[str, Any]],
    catalog: ViewerCatalog,
) -> dict[str, Any]:
    """@brief 从唤醒观察事件提取当刻客观处境、体感数值、门禁与待办状态。"""
    obs_data = observations[-1].get("data", {}) if observations else {}
    env_layer = obs_data.get("environment_layer", {})
    todo_layer = obs_data.get("todo_layer", {})
    tool_layer = obs_data.get("tool_layer", {})
    loc_info = env_layer.get("location", {})
    loc_name = loc_info.get("name") or wording_adapter.render_location_name(catalog, obs_data.get("location_id"))
    body = obs_data.get("body", {})
    gate = tool_layer.get("gate") or {
        "main_slot_busy": False, "side_slot_busy": False, "sleeping": False,
        "in_transit": False, "pending_conclusions": [],
    }
    return {
        "location_name": loc_name,
        "session_kind": loc_info.get("session_kind", "stay"),
        "weather": env_layer.get("weather"),
        "balance_fen": obs_data.get("balance_fen"),
        "body_levels": body.get("levels") or env_layer.get("body", {}),
        "body_values": body.get("values", {}),
        "gate": gate,
        "active_activities": obs_data.get("active_activities", []),
        "paused_activities": todo_layer.get("paused_activities", []),
        "errands": todo_layer.get("errands", []),
        "orders": todo_layer.get("orders", []),
        "day_plan": todo_layer.get("day_plan"),
    }


def _has_fold_summary_hint(req: dict[str, Any]) -> bool:
    """@brief 快速判断主请求首条用户消息是否可能携带折叠摘要字段，避免无压缩时整包切片。"""
    msgs = req.get("data", {}).get("request", {}).get("messages")
    if not isinstance(msgs, list):
        return False
    for msg in msgs:
        if isinstance(msg, dict) and msg.get("role") == "user":
            content = msg.get("content")
            return isinstance(content, str) and "折叠摘要" in content
    return False


def _extract_compaction(
    events: list[dict[str, Any]],
    main_reqs: list[dict[str, Any]],
) -> dict[str, Any]:
    """@brief 提取本次唤醒日内 Compaction 元信息与折叠摘要。"""
    comp_ev = next(
        (ev for ev in events if ev.get("event_type") == "environment_event"
         and ev.get("data", {}).get("kind") == "day_session_compacted"),
        None,
    )
    fold_summary = None
    for ev in reversed(events):
        if ev.get("event_type") == "observation":
            fold_summary = ev.get("data", {}).get("memory_layer", {}).get("折叠摘要")
            if fold_summary is not None:
                break
    if fold_summary is None and main_reqs and (comp_ev is not None or _has_fold_summary_hint(main_reqs[0])):
        parsed = parse_request_layers(main_reqs[0])
        mem_blk = next((b for b in parsed["blocks"] if b.get("key") == "memory" and "value" in b), None)
        if mem_blk is not None:
            fold_summary = mem_blk["value"].get("折叠摘要")
    if comp_ev is None:
        return {
            "compacted": False, "compacted_through_seq": None, "before_tokens": None,
            "after_tokens": None, "folded_groups": None, "kept_tail_groups": None,
            "fold_summary": fold_summary,
        }
    d = comp_ev.get("data", {})
    return {
        "compacted": True,
        "compacted_through_seq": d.get("compacted_through_seq"),
        "before_tokens": d.get("before_tokens"),
        "after_tokens": d.get("after_tokens"),
        "folded_groups": d.get("folded_groups"),
        "kept_tail_groups": d.get("kept_tail_groups"),
        "fold_summary": fold_summary,
    }


def _extract_incoming_boundary(main_reqs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 从唤醒首轮主请求末尾连续 role=tool 消息提取入站边界差量。"""
    if not main_reqs:
        return []
    messages = main_reqs[0].get("data", {}).get("request", {}).get("messages", [])
    trailing: list[dict[str, Any]] = []
    for msg in reversed(messages):
        if not isinstance(msg, dict) or msg.get("role") != "tool":
            break
        trailing.append(msg)
    trailing.reverse()
    boundary_items: list[dict[str, Any]] = []
    for msg in trailing:
        payload = _try_json_silent(msg.get("content"))
        if isinstance(payload, dict) and ("boundary" in payload or "changes" in payload):
            boundary_items.append({
                "tool_call_id": msg.get("tool_call_id"),
                "boundary": payload.get("boundary", {}),
                "changes": payload.get("changes", {}),
                "result": payload.get("result", {}),
            })
    return boundary_items


def _extract_reminded_errands(
    conn: sqlite3.Connection,
    agent_info: tuple[int, int],
    incoming_boundary: list[dict[str, Any]],
    main_reqs: list[dict[str, Any]],
) -> list[str]:
    """@brief 从进度层边界差量或个人事务生命周期表提取本次唤醒提醒的事务名。"""
    agent_id, occurred_at = agent_info
    found: list[str] = []
    for item in incoming_boundary:
        prog = item.get("changes", {}).get("进度层", {})
        ev_list = prog.get("events_append") or prog.get("events") or []
        for rec in ev_list:
            if isinstance(rec, dict) and rec.get("type") == "errand_reminder" and rec.get("errand"):
                found.append(str(rec["errand"]))
    if not incoming_boundary and main_reqs:
        msgs = main_reqs[0].get("data", {}).get("request", {}).get("messages", [])
        if len(msgs) == 2:
            parsed = parse_request_layers(main_reqs[0])
            prog_blk = next((b for b in parsed["blocks"] if b.get("key") == "progress" and "value" in b), None)
            for rec in (prog_blk["value"].get("events", []) if prog_blk else []):
                if isinstance(rec, dict) and rec.get("type") == "errand_reminder" and rec.get("errand"):
                    found.append(str(rec["errand"]))
    rows = conn.execute(
        "SELECT name FROM errand_lifecycle WHERE agent_id = ? AND kind = 'errand_reminded' "
        "AND occurred_at = ? ORDER BY event_seq ASC",
        (agent_id, occurred_at),
    ).fetchall()
    found.extend(r[0] for r in rows if r[0])
    return list(dict.fromkeys(found))


def _pair_requests_and_responses(
    events: list[dict[str, Any]],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any] | None]], list[tuple[dict[str, Any], dict[str, Any] | None]]]:
    """@brief 将模型请求与对应响应分别配对为主循环轮次和子会话轮次。"""
    resps = [ev for ev in events if ev.get("event_type") == "model_response"]
    resp_by_req_id = {ev["caused_by"][0]: ev for ev in resps if ev.get("caused_by")}
    resp_by_call_id = {ev.get("data", {}).get("call_id"): ev for ev in resps if ev.get("data", {}).get("call_id")}
    main_pairs: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    sub_pairs: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for ev in events:
        if ev.get("event_type") != "model_request":
            continue
        resp = resp_by_req_id.get(ev.get("event_id")) or resp_by_call_id.get(ev.get("data", {}).get("call_id"))
        purpose = ev.get("data", {}).get("purpose")
        if purpose in ("search_session", "assistant_session", "content_filter"):
            sub_pairs.append((ev, resp))
        else:
            main_pairs.append((ev, resp))
    return main_pairs, sub_pairs


def _tool_responses_from_next_req(next_req: dict[str, Any] | None) -> tuple[dict[str, Any], str | None]:
    """@brief 从下一轮模型请求的末尾消息提取工具回执与前轮助理思考内容。"""
    if next_req is None:
        return {}, None
    msgs = next_req.get("data", {}).get("request", {}).get("messages", [])
    responses: dict[str, Any] = {}
    reasoning: str | None = None
    for msg in msgs:
        if not isinstance(msg, dict):
            continue
        if msg.get("role") == "tool" and msg.get("tool_call_id"):
            parsed = _try_json_silent(msg.get("content"))
            responses[msg["tool_call_id"]] = parsed if parsed is not None else msg.get("content")
    for msg in reversed(msgs):
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            reasoning = extract_reasoning_text(msg)
            break
    return responses, reasoning


def _index_action_outcomes(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """@brief 汇总本次唤醒的全部动作请求、受理、拒绝与结果元数据。"""
    by_aid: dict[str, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for ev in events:
        etype, aid = ev.get("event_type"), ev.get("action_id")
        if not aid:
            continue
        data = ev.get("data", {})
        if etype == "action_requested":
            entry = {
                "action_id": aid, "tool_name": data.get("tool_name"), "request": data.get("request"),
                "self_note": data.get("self_note"), "status": "requested",
                "error_code": None, "reason": None, "fix": None, "activity_id": None, "snapshot": None,
            }
            by_aid[aid] = entry
            ordered.append(entry)
        elif aid in by_aid:
            entry = by_aid[aid]
            if etype == "action_accepted":
                entry["status"] = "accepted"
                entry["activity_id"] = ev.get("activity_id") or data.get("activity_id")
                entry["snapshot"] = data.get("activity")
            elif etype == "action_rejected":
                entry["status"] = "rejected"
                entry["error_code"] = data.get("error_code")
                entry["reason"] = data.get("reason")
                entry["fix"] = data.get("fix")
            elif etype == "action_result":
                entry["status"] = data.get("status") or entry["status"]
                entry["error_code"] = data.get("error_code") or entry["error_code"]
                entry["reason"] = data.get("reason") or data.get("message") or entry["reason"]
                entry["fix"] = data.get("fix") or entry["fix"]
                if data.get("data", {}).get("activity"):
                    entry["snapshot"] = data["data"]["activity"]
                    entry["activity_id"] = entry["snapshot"].get("activity_id") or entry["activity_id"]
    return ordered


def _build_sub_sessions(
    sub_pairs: list[tuple[dict[str, Any], dict[str, Any] | None]],
    outcomes: list[dict[str, Any]],
    catalog: ViewerCatalog,
) -> dict[str, dict[str, Any]]:
    """@brief 按所属活动或动作编号组装搜索、个人助手与内容过滤子会话完整轨迹及核验结果。"""
    grouped: dict[str, list[tuple[dict[str, Any], dict[str, Any] | None]]] = {}
    for req, resp in sub_pairs:
        key = req.get("activity_id") or req.get("action_id") or req.get("data", {}).get("call_id")
        if key:
            grouped.setdefault(str(key), []).append((req, resp))
    outcome_by_aid = {o["activity_id"]: o for o in outcomes if o.get("activity_id")}
    outcome_by_action = {o["action_id"]: o for o in outcomes if o.get("action_id")}
    sessions: dict[str, dict[str, Any]] = {}
    for key, pairs in grouped.items():
        outcome = outcome_by_aid.get(key) or outcome_by_action.get(key)
        sessions[key] = _single_sub_session(key, pairs, outcome, catalog)
    return sessions


def _sub_session_context(
    first_req: dict[str, Any],
    snap_data: dict[str, Any],
    outcome: dict[str, Any] | None,
    catalog: ViewerCatalog,
) -> tuple[str | None, str]:
    """@brief 解析子会话所属应用名称及查询、提问或内容过滤意图摘要。"""
    app_id = snap_data.get("app_id")
    app_name = wording_adapter.render_app_name(catalog, app_id) if app_id else None
    query_or_prompt = snap_data.get("query") or snap_data.get("prompt") or ""
    if app_name and query_or_prompt:
        return app_name, query_or_prompt
    req_body = (outcome or {}).get("request") if isinstance((outcome or {}).get("request"), dict) else {}
    msgs = first_req.get("data", {}).get("request", {}).get("messages") or []
    user_msg = next((m for m in msgs if isinstance(m, dict) and m.get("role") == "user"), None)
    payload = _try_json_silent(user_msg.get("content")) if isinstance(user_msg, dict) else None
    if isinstance(payload, dict):
        app_name = app_name or payload.get("app_name")
        query_or_prompt = query_or_prompt or payload.get("intent") or ""
    if not app_name and isinstance(req_body.get("target"), str):
        app_name = req_body["target"]
    if not query_or_prompt and isinstance(req_body.get("detail"), str):
        query_or_prompt = req_body["detail"]
    return app_name, query_or_prompt


def _single_sub_session(
    aid: str,
    pairs: list[tuple[dict[str, Any], dict[str, Any] | None]],
    outcome: dict[str, Any] | None,
    catalog: ViewerCatalog,
) -> dict[str, Any]:
    """@brief 组装单个搜索、个人助手或内容过滤子会话对象。"""
    first_req = pairs[0][0]
    purpose = first_req.get("data", {}).get("purpose", "search_session")
    snap = (outcome or {}).get("snapshot") or {}
    snap_data = snap.get("data", {})
    app_name, query_or_prompt = _sub_session_context(first_req, snap_data, outcome, catalog)
    sub_turns = []
    submitted_payload: dict[str, Any] = {}
    submit_tools = ("submit_search_results", "submit_assistant_reply", "submit_content_filter")
    for idx, (req, resp) in enumerate(pairs, start=1):
        next_req = pairs[idx][0] if idx < len(pairs) else None
        tool_resps, hist_reasoning = _tool_responses_from_next_req(next_req)
        calls = _raw_msg_tool_calls(resp)
        for c in calls:
            if c.get("id") in tool_resps:
                c["tool_response"] = tool_resps[c["id"]]
            if c["name"] in submit_tools:
                submitted_payload = c["arguments"] if isinstance(c["arguments"], dict) else {}
        sub_turns.append({
            "turn_index": idx, "req_seq": req.get("event_seq"),
            "resp_seq": resp.get("event_seq") if resp else None,
            "reasoning_content": (extract_reasoning_text(resp) if resp else None) or hist_reasoning,
            "tool_calls": calls,
        })
    answer = snap_data.get("answer") if isinstance(snap_data.get("answer"), dict) else {}
    summary_or_reply = (
        answer.get("summary") or answer.get("reply") or submitted_payload.get("summary")
        or submitted_payload.get("reply") or submitted_payload.get("reason") or ""
    )
    finished = bool(answer or snap.get("status") == "completed" or (purpose == "content_filter" and submitted_payload))
    _, label = _classify_request(first_req.get("data", {}).get("request"), purpose)
    return {
        "kind": purpose, "label": label, "activity_id": aid, "app_name": app_name,
        "query_or_prompt": query_or_prompt, "thread_turn": snap_data.get("thread_turn"),
        "new_chat": snap_data.get("new_chat"), "turns": sub_turns,
        "fact_guard_result": {
            "summary_or_reply": summary_or_reply,
            "goods_rows": answer.get("goods_rows", []),
            "place_rows": answer.get("place_rows", []),
            "state": "finished" if finished else "unfinished",
        },
    }


def _raw_msg_tool_calls(resp: dict[str, Any] | None) -> list[dict[str, Any]]:
    """@brief 提取模型响应首条消息中的原生 tool_calls 并解析参数字典。"""
    if not resp:
        return []
    choices = resp.get("data", {}).get("response", {}).get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return []
    raw_calls = choices[0].get("message", {}).get("tool_calls") or []
    result: list[dict[str, Any]] = []
    for call in raw_calls:
        fn = call.get("function", {})
        raw_args = fn.get("arguments")
        parsed_args = _try_json_silent(raw_args) if isinstance(raw_args, str) else raw_args
        result.append({
            "id": call.get("id"),
            "name": fn.get("name"),
            "arguments": parsed_args if parsed_args is not None else raw_args,
        })
    return result


def _match_tool_calls(
    raw_calls: list[dict[str, Any]],
    tool_resps: dict[str, Any],
    outcomes: list[dict[str, Any]],
    consumed: set[str],
    sub_sessions: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """@brief 将本轮工具调用与沙盒回执、世界动作结局及内嵌子会话配对。"""
    enriched: list[dict[str, Any]] = []
    attached_subs: list[dict[str, Any]] = []
    for call in raw_calls:
        t_resp = tool_resps.get(call["id"])
        matched = None
        if call["name"] not in _SANDBOX_READ_TOOLS:
            matched = next(
                (o for o in outcomes if o["action_id"] not in consumed and o["tool_name"] == call["name"]),
                None,
            )
            if matched:
                consumed.add(matched["action_id"])
        if matched is not None:
            outcome_obj = {
                "status": matched["status"], "error_code": matched["error_code"],
                "reason": matched["reason"], "fix": matched["fix"], "self_note": matched["self_note"],
            }
            if matched.get("activity_id") and matched["activity_id"] in sub_sessions:
                attached_subs.append(sub_sessions[matched["activity_id"]])
            if (
                matched.get("action_id")
                and matched["action_id"] != matched.get("activity_id")
                and matched["action_id"] in sub_sessions
            ):
                attached_subs.append(sub_sessions[matched["action_id"]])
        else:
            ok = t_resp.get("ok") if isinstance(t_resp, dict) else True
            outcome_obj = {
                "status": "completed" if ok is not False else "rejected",
                "error_code": t_resp.get("error_code") if isinstance(t_resp, dict) else None,
                "reason": t_resp.get("reason") if isinstance(t_resp, dict) else None,
                "fix": t_resp.get("fix") if isinstance(t_resp, dict) else None,
                "self_note": None,
            }
        enriched.append({**call, "tool_response": t_resp, "action_outcome": outcome_obj})
    return enriched, attached_subs


def _build_turns(
    main_pairs: list[tuple[dict[str, Any], dict[str, Any] | None]],
    call_classes: dict[int, str],
    outcomes: list[dict[str, Any]],
    sub_sessions: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """@brief 构建唤醒内部逐轮推理卡片与内嵌子会话列表。"""
    turns: list[dict[str, Any]] = []
    consumed: set[str] = set()
    used_subs: set[str] = set()
    for idx, (req, resp) in enumerate(main_pairs):
        next_req = main_pairs[idx + 1][0] if idx + 1 < len(main_pairs) else None
        tool_resps, hist_reasoning = _tool_responses_from_next_req(next_req)
        reasoning = (extract_reasoning_text(resp) if resp else None) or hist_reasoning
        resp_body = resp.get("data", {}).get("response", {}) if resp else {}
        choices = resp_body.get("choices") or []
        msg0 = choices[0].get("message", {}) if choices and isinstance(choices[0], dict) else {}
        asst_content = msg0.get("content") if isinstance(msg0, dict) else None
        calls, attached = _match_tool_calls(_raw_msg_tool_calls(resp), tool_resps, outcomes, consumed, sub_sessions)
        used_subs.update(s["activity_id"] for s in attached)
        turns.append({
            "turn_index": idx + 1, "req_seq": req.get("event_seq"),
            "resp_seq": resp.get("event_seq") if resp else None,
            "call_class": call_classes.get(req.get("event_seq"), "turn_with_history"),
            "model": resp_body.get("model") or req.get("data", {}).get("request", {}).get("model"),
            "usage": resp_body.get("usage") or {},
            "reasoning_content": reasoning, "assistant_content": asst_content,
            "tool_calls": calls, "sub_sessions": attached,
        })
    if turns:
        for aid, sub in sub_sessions.items():
            if aid not in used_subs:
                turns[-1]["sub_sessions"].append(sub)
    return turns


def _load_prev_stage_blocks(
    conn: sqlite3.Connection,
    layout: CacheLayout,
    agent_id: int,
    req_seq: int,
    stage: str,
) -> list[dict[str, Any]]:
    """@brief 水合同人物同阶段前一次模型请求切片，行动阶段仅匹配行动类调用。"""
    if stage == "action":
        prev_row = conn.execute(
            "SELECT req_seq FROM model_calls WHERE agent_id = ? AND req_seq < ? "
            "AND call_class IN ('fresh_decision_turn', 'turn_with_history', 'truncation_retry') "
            "ORDER BY req_seq DESC LIMIT 1",
            (agent_id, req_seq),
        ).fetchone()
    else:
        cur_cls = conn.execute("SELECT call_class FROM model_calls WHERE req_seq = ?", (req_seq,)).fetchone()
        if not cur_cls:
            return []
        prev_row = conn.execute(
            "SELECT req_seq FROM model_calls WHERE agent_id = ? AND req_seq < ? "
            "AND call_class = ? ORDER BY req_seq DESC LIMIT 1",
            (agent_id, req_seq, cur_cls[0]),
        ).fetchone()
    if prev_row is None:
        return []
    idx_row = conn.execute(
        "SELECT byte_offset, byte_length FROM event_index WHERE event_seq = ?", (prev_row[0],),
    ).fetchone()
    b_off, b_len = idx_row if idx_row else (None, None)
    prev_raw = sources.read_raw_event(layout.identity, prev_row[0], b_off, b_len)
    return parse_request_layers(prev_raw)["blocks"]


def _build_full_audit(
    conn: sqlite3.Connection,
    layout: CacheLayout,
    main_pairs: list[tuple[dict[str, Any], dict[str, Any] | None]],
    agent_id: int,
) -> list[dict[str, Any]]:
    """@brief 按需水合同人物同阶段前一次请求，生成完整七层切片与块级对照。"""
    audit_rows: list[dict[str, Any]] = []
    prev_blocks_by_stage: dict[str, list[dict[str, Any]]] = {}
    for idx, (req, resp) in enumerate(main_pairs, start=1):
        req_seq = int(req["event_seq"])
        parsed = parse_request_layers(req)
        stage = parsed["stage"]
        if stage not in prev_blocks_by_stage:
            prev_blocks_by_stage[stage] = _load_prev_stage_blocks(conn, layout, agent_id, req_seq, stage)
        diff = compare_request_blocks(parsed["blocks"], prev_blocks_by_stage[stage])
        audit_rows.append({
            "turn_index": idx, "req_seq": req_seq, **parsed,
            "diff": diff, "raw_request": req, "raw_response": resp,
        })
        prev_blocks_by_stage[stage] = parsed["blocks"]
    return audit_rows


def inspect_wakeup(
    layout: CacheLayout, catalog: ViewerCatalog, wakeup_id: str, include_full: bool = False,
) -> dict[str, Any]:
    """@brief 按需水合单次唤醒的完整因果现场、子会话及可选七层请求审计。"""
    if not wakeup_id or not isinstance(wakeup_id, str):
        logging.error("Invalid wakeup_id: %r", wakeup_id)
        raise ViewerBadRequestError("wakeup_id must be a non-empty string")
    names = sources.read_agent_names(layout.identity)
    conn = indexer.open_cache_ro(layout.cache_path)
    try:
        row = conn.execute(
            "SELECT agent_id, local_date, occurred_at, wake_reasons_json FROM wakeup_sessions WHERE wakeup_id = ?",
            (wakeup_id,),
        ).fetchone()
        if row is None:
            logging.error("Wakeup not found: %s", wakeup_id)
            raise ViewerNotFoundError(f"Wakeup not found: {wakeup_id}")
        agent_id, local_date, occurred_at, reasons_json = row
        events, call_classes = _hydrate_wakeup_events(conn, layout, wakeup_id)
        main_pairs, sub_pairs = _pair_requests_and_responses(events)
        main_reqs = [req for req, _ in main_pairs]
        incoming = _extract_incoming_boundary(main_reqs)
        reminded = _extract_reminded_errands(conn, (agent_id, occurred_at), incoming, main_reqs)
        outcomes = _index_action_outcomes(events)
        sub_sessions = _build_sub_sessions(sub_pairs, outcomes, catalog)
        observations = [ev for ev in events if ev.get("event_type") == "observation"]
        full_audit = _build_full_audit(conn, layout, main_pairs, agent_id) if include_full else None
        return {
            "wakeup": {
                "wakeup_id": wakeup_id, "agent_id": agent_id,
                "agent_name": names.get(agent_id, f"agent {agent_id}"),
                "local_date": local_date, "occurred_at": occurred_at,
                "wake_reasons": json.loads(reasons_json), "reminded_errands": reminded,
                **_wakeup_neighbors(conn, agent_id, wakeup_id),
            },
            "situation": _extract_situation(observations, catalog),
            "compaction": _extract_compaction(events, main_reqs),
            "incoming_boundary": incoming,
            "turns": _build_turns(main_pairs, call_classes, outcomes, sub_sessions),
            "full_audit": full_audit,
        }
    except Exception as error:
        logging.error("Inspect wakeup %s failed: %s", wakeup_id, error)
        raise
    finally:
        conn.close()
