"""@brief 恢复严格核对真实容器、内容进度和冻结行程。"""
from __future__ import annotations
import logging
import math
from collections.abc import Mapping

from worldmock.foundation.errors import IntegrityError
from worldmock.simulation_engine.activities.content.interact import RELIEF_PER_HOUR
from worldmock.simulation_engine.activities.travel.travel import persisted_trip
from worldmock.simulation_engine.commerce.purchase.order_apps import order_app_ids
from worldmock.state.interaction.requests import ASSISTANT_PROMPT_MAX_CHARS
from worldmock.state.world.kinds import ActivityKind
from worldmock.state.world.world import WorldState

_CONTENT_FIELDS = {"action", "app_id", "content_id", "start_position_seconds", "pinned_by_push_id", "accepted_event_id",
                   "draw_index", "played", "exertion", "relaxation_relief_per_hour", "social_relief_per_hour"}


def validate_activity_targets(state: WorldState, catalog, persona_by_id) -> None:
    """@brief 所有持久活动必须属于运行人物集合和同一冻结目录，不接受退役字段。"""
    owners = persona_by_id if isinstance(persona_by_id, Mapping) else {persona_by_id.agent_id: persona_by_id}
    for activity in state.activities.values():
        if not _target_is_valid(activity, catalog, owners):
            logging.error("Persisted activity target is invalid: %s", activity.activity_id)
            raise IntegrityError("Persisted activity target is invalid")


def _target_is_valid(activity, catalog, owners: Mapping) -> bool:
    """@brief 互动核对内容绑定与顺播队列，出行核对路线，搜索核对限定 app 与查询载荷。"""
    if activity.agent_id not in owners or activity.location_id not in catalog.locations:
        return False
    if not _queue_is_valid(activity, catalog):
        return False
    if activity.kind == ActivityKind.TRAVEL:
        return _travel_target_is_valid(activity, catalog)
    if activity.destination_id is not None:
        return False
    if activity.kind == ActivityKind.SEARCH:
        return _search_target_is_valid(activity, catalog)
    if activity.kind == ActivityKind.ASSISTANT:
        return _assistant_target_is_valid(activity, catalog)
    if activity.kind != ActivityKind.INTERACT:
        return True
    data = activity.data
    if not isinstance(data.get("accepted_event_id"), str) or not data["accepted_event_id"]:
        return False
    if data.get("action") != "interact" or "content_id" not in data or "app_id" not in data:
        return False
    app = catalog.apps.get(data["app_id"]) if isinstance(data["app_id"], str) else None
    if data["app_id"] is not None and (app is None or app.role != "content"):
        return False
    content = catalog.contents.get(data["content_id"])
    if set(data) != _CONTENT_FIELDS or not _content_binding(content, activity, catalog):
        return False
    if (data["exertion"] != content.exertion
            or data["relaxation_relief_per_hour"] != RELIEF_PER_HOUR[content.relaxation_relief]
            or data["social_relief_per_hour"] != RELIEF_PER_HOUR[content.social_relief]):
        return False
    if not _position_is_valid(data["start_position_seconds"], content.duration_seconds):
        return False
    if not _position_is_valid(activity.media_position_seconds, content.duration_seconds):
        return False
    index, pinned = data["draw_index"], data["pinned_by_push_id"]
    if type(index) is not int or index < 0 or (pinned is not None and (not isinstance(pinned, str) or not pinned)):
        return False
    return _played_is_valid(data["played"], activity, catalog)

def _queue_is_valid(activity, catalog) -> bool:
    """@brief 核验活动顺播队列与自动顺播标志：非内容 app 恒为空队列且启停为真，内容 app 仅含所属应用已登记内容。"""
    is_content_app = activity.kind == ActivityKind.INTERACT and activity.data.get("app_id") is not None
    if not is_content_app:
        return activity.approved_queue == () and activity.autoplay_enabled is True
    if not activity.autoplay_enabled and activity.approved_queue:
        return False
    app_id = activity.data.get("app_id")
    if not isinstance(app_id, str):
        return False
    for cid in activity.approved_queue:
        queued = catalog.contents.get(cid)
        if queued is None or app_id not in queued.app_ids:
            return False
    return True


def _content_binding(content, activity, catalog) -> bool:
    """@brief app 绑定与当前活动开始地点类型分别验证，不能借用另一侧候选。"""
    if content is None:
        return False
    if activity.data["app_id"] is not None:
        return activity.data["app_id"] in content.app_ids
    return catalog.locations[activity.location_id].kind in content.location_kinds

def _played_is_valid(played, activity, catalog) -> bool:
    """@brief 已完成消费区间仍须属于原容器且达到真实内容末端。"""
    if not isinstance(played, list):
        return False
    for row in played:
        if not isinstance(row, dict) or set(row) != {"content_id", "from_position", "to_position"}:
            return False
        content = catalog.contents.get(row["content_id"])
        if not _content_binding(content, activity, catalog):
            return False
        if not _position_is_valid(row["from_position"], content.duration_seconds):
            return False
        if row["from_position"] == content.duration_seconds or row["to_position"] != content.duration_seconds:
            return False
    return True

def _position_is_valid(position, duration_seconds: int) -> bool:
    """@brief 秒数必须有限且不超过内容总长，布尔值不是秒数。"""
    return type(position) in {int, float} and math.isfinite(position) and 0 <= position <= duration_seconds

def _search_target_is_valid(activity, catalog) -> bool:
    """@brief 搜索活动的意向与限定下单应用必须在当前环境秩序范围之内。"""
    data = activity.data
    if data.get("action") != "search" or not isinstance(data.get("query"), str) or not data["query"].strip():
        return False
    app_id = data.get("app_id")
    if app_id is not None and app_id not in order_app_ids(catalog):
        return False
    return isinstance(data.get("scoped"), bool)


def _assistant_target_is_valid(activity, catalog) -> bool:
    """@brief 核对个人助手活动绑定的应用身份、会话标识、轮次号、提问与可选答案结构。"""
    data = activity.data
    if data.get("action") != "assistant" or data.get("app_id") not in catalog.assistant_app_ids:
        return False
    if not isinstance(data.get("thread_id"), str) or not data["thread_id"].strip():
        return False
    if type(data.get("thread_turn")) is not int or data["thread_turn"] < 1:
        return False
    if not isinstance(data.get("new_chat"), bool):
        return False
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= ASSISTANT_PROMPT_MAX_CHARS:
        return False
    accepted_id = data.get("accepted_event_id")
    if "accepted_event_id" in data and (not isinstance(accepted_id, str) or not accepted_id):
        return False
    if "answer" not in data:
        return True
    answer = data["answer"]
    return (
        isinstance(answer, dict)
        and isinstance(answer.get("reply"), str)
        and bool(answer["reply"].strip())
        and isinstance(answer.get("goods_rows"), list)
        and isinstance(answer.get("place_rows"), list)
    )


def _travel_target_is_valid(activity, catalog) -> bool:
    """@brief 冻结行程按原出行方式和原天气核对，不随之后天气重新规划。"""
    if "navigation_app_id" in activity.data:
        return False
    try:
        persisted_trip(catalog, activity)
    except (IntegrityError, KeyError, ValueError):
        logging.error("Persisted travel plan does not match its catalog")
        return False
    return True
