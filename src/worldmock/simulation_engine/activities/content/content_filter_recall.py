"""@brief 按需内容过滤的确定性粗召回（Recall-K）、精简画像与近期记忆摘要构造。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from worldmock.configuration.inputs.models import PersonaConfig
from worldmock.exchange_engine.definitions.constants import (
    CONTENT_FILTER_BATCH_SIZE,
    CONTENT_FILTER_MAX_REROLLS,
)
from worldmock.foundation.randomness import random_stream
from worldmock.foundation.time.readable import entry_clock, local_date
from worldmock.resource_engine.catalog.models import Catalog, Content
from worldmock.simulation_engine.activities.content.content_select import (
    ContentRequest,
    _position,
    _rounds,
    eligible_contents,
    interact_reserved_content_ids,
    reserved_content_ids,
)
from worldmock.simulation_engine.observation.memory import days
from worldmock.simulation_engine.observation.wording.content_prerequisite import (
    content_units,
    unit_target_episode,
)
from worldmock.state.decisions.content_filter import ContentFilterCandidate
from worldmock.state.world.agent import AgentState
from worldmock.state.world.world import WorldState

if TYPE_CHECKING:
    from worldmock.simulation_engine.world.context import EngineContext

#: 中文基本区连续片段匹配正则，用于提取双字切片（bigram）。
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
#: ASCII 字母数字词元匹配正则。
_ASCII_TOKEN = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True, slots=True)
class RecallQuery:
    """@brief 单次按需内容粗召回的通道、稳定随机键与可选人物意图。"""

    #: 触发通道：app 推送（app_push）或主动打开内容应用（interact）。
    channel: Literal["app_push", "interact"]
    #: 确定性打散使用的稳定随机键前缀。
    seed_key: str
    #: 人物主动打开内容应用时给出的简短意图；休闲浏览或推送时为 None。
    intent: str | None = None
    #: 人物当前请求附带的简短自述备注；缺省为 None。
    self_note: str | None = None


def recall_batches(
    catalog: Catalog,
    state: WorldState,
    request: ContentRequest,
    query: RecallQuery,
) -> tuple[tuple[ContentFilterCandidate, ...], ...]:
    """@brief 在合格代表集上按通道规则、词面相关性与确定性随机流切出至多四批互不相交候选。

    @param catalog 冻结环境目录。
    @param state 当前只读世界状态（或到达预览状态）。
    @param request 人物、应用与停留地点请求。
    @param query 通道、随机键与可选意图查询。
    @return 长度 0 至 4 的候选批次元组，每批至多 CONTENT_FILTER_BATCH_SIZE 条。
    """
    agent = state.agents[request.agent_id]
    targets = _unit_representatives(catalog, state, request, agent)
    if not targets:
        return ()
    if query.channel == "app_push":
        reserved = reserved_content_ids(state, request)
        targets = [item for item in targets if item.pushable and item.content_id not in reserved]
    else:
        reserved = interact_reserved_content_ids(state, request)
        non_reserved = [item for item in targets if item.content_id not in reserved]
        if non_reserved:
            targets = non_reserved
    if not targets:
        return ()
    query_tokens = _query_tokens(query)
    scored: list[tuple[tuple[Any, ...], Content]] = []
    for target in targets:
        lex_score = _lexical_score(query_tokens, target) if query_tokens else 0
        position = _position(agent, target)
        completed_rounds = _rounds(agent, target)
        rng_score = random_stream(state.random_state, f"{query.seed_key}:{target.content_id}").random()
        sort_key = (-lex_score, 0 if position > 0 else 1, 0 if completed_rounds == 0 else 1,
                    rng_score, target.content_id)
        scored.append((sort_key, target))
    scored.sort(key=lambda pair: pair[0])
    limit = (1 + CONTENT_FILTER_MAX_REROLLS) * CONTENT_FILTER_BATCH_SIZE
    projected = [_candidate(target, agent) for _, target in scored[:limit]]
    return tuple(
        tuple(projected[index:index + CONTENT_FILTER_BATCH_SIZE])
        for index in range(0, len(projected), CONTENT_FILTER_BATCH_SIZE)
    )


def build_persona_brief(persona: PersonaConfig) -> dict[str, Any]:
    """@brief 构造专供内容过滤模型使用的固定七键精简画像（不含任何物理超参与黑名单键）。

    @param persona 人物配置（PersonaConfig v6）。
    @return 固定七键精简画像字典。
    """
    return {
        "name": persona.name,
        "age": persona.physiology.age,
        "occupation": persona.sociology.occupation,
        "constitution": persona.physiology.constitution,
        "content_preferences": list(persona.psychology.preferences.content),
        "apps": list(persona.psychology.preferences.apps),
        "social_style": persona.sociology.social_style,
    }


def build_recent_memory(
    context: EngineContext,
    agent_id: int,
    moment: int,
    max_chars: int = 1200,
) -> tuple[str, ...]:
    """@brief 按时间正序汇总最近三日日回顾、当日已发布唤醒条目与刚完成的跨应用内容进度并裁剪至字符上限。

    @param context 唯一引擎上下文。
    @param agent_id 目标人物编号。
    @param moment 当前或目标触发时刻（UTC epoch 秒）。
    @param max_chars 返回摘要总字符上限，默认 1200。
    @return 按时间正序排列的近期记忆摘要元组。
    """
    if max_chars <= 0:
        return ()
    items = [*_digest_memory_lines(context, agent_id), *_today_memory_lines(context, agent_id, moment)]
    return _trim_recent_memory(items, max_chars)


def _unit_representatives(
    catalog: Catalog,
    state: WorldState,
    request: ContentRequest,
    agent: AgentState,
) -> list[Content]:
    """@brief 提取合格内容各单元当前唯一未耗尽代表集。"""
    contents = eligible_contents(catalog, state, request)
    found: list[Content] = []
    for unit in content_units(contents):
        target = unit_target_episode(unit, agent)
        if target is not None:
            found.append(target)
    return found


def _query_tokens(query: RecallQuery) -> set[str]:
    """@brief 仅在 interact 通道且存在意图或自述备注时提取词面匹配词元。"""
    if query.channel != "interact":
        return set()
    query_text = (query.intent or "").strip() or (query.self_note or "").strip()
    return _extract_tokens(query_text) if query_text else set()


def _extract_tokens(text: str) -> set[str]:
    """@brief 提取文本中的 CJK 双字切片（bigram）与小写 ASCII 词元。"""
    tokens: set[str] = set()
    for run in _CJK_RUN.findall(text):
        if len(run) >= 2:
            tokens.update(run[idx:idx + 2] for idx in range(len(run) - 1))
    tokens.update(_ASCII_TOKEN.findall(text.lower()))
    return tokens


def _lexical_score(query_tokens: set[str], target: Content) -> int:
    """@brief 计算查询词元与候选标题、系列名及摘要的词面相关性得分。"""
    series_title = target.series.title if target.series is not None else ""
    title_tokens = _extract_tokens(f"{target.title} {series_title}")
    summary_tokens = _extract_tokens(target.summary)
    title_lower = target.title.lower()
    score = 0
    for token in query_tokens:
        if token in title_tokens:
            score += 2
        if token in summary_tokens:
            score += 1
        if len(token) >= 2 and token in title_lower:
            score += 3
    return score


def _candidate(target: Content, agent: AgentState) -> ContentFilterCandidate:
    """@brief 将目录内容条目与人物共享进度投影为过滤候选数据传输对象。"""
    return ContentFilterCandidate(
        content_id=target.content_id,
        title=target.title,
        summary=target.summary,
        duration_seconds=target.duration_seconds,
        completed_rounds=_rounds(agent, target),
        position_seconds=_position(agent, target),
        series_title=None if target.series is None else target.series.title,
        series_episode=None if target.series is None else target.series.episode,
        repeatable=target.repeatable,
    )


def _digest_memory_lines(context: EngineContext, agent_id: int) -> list[str]:
    """@brief 读取最近至多三个已登记日回顾的非空类正文并按日期正序格式化。"""
    digests = days.day_digests(context.store, agent_id, context.store.last_event_seq)
    lines: list[str] = []
    for day, digest in list(digests.items())[-3:]:
        for category, text in digest.texts.items():
            if text.strip():
                lines.append(f"{day} [{category}] {text}")
    return lines


def _today_memory_lines(context: EngineContext, agent_id: int, moment: int) -> list[str]:
    """@brief 汇总当日已发布唤醒条目与已发布界之后当日已完成内容的实时标题行。"""
    published = days.published_today(
        context.inputs, context.store, agent_id, moment, context.store.last_event_seq,
    )
    lines: list[str] = []
    for entry in published.entries:
        parts = (*(line.text for line in entry.lines), *(item.text for item in entry.items))
        body = "；".join(part for part in parts if part)
        if body:
            lines.append(f"{entry.clock} [{entry.category}] {body}")
    zone = context.config.timezone
    today = local_date(moment, zone)
    seen_titles: set[str] = set()
    for event in context.store.read_agent_events("activity_progress", agent_id, after=published.published):
        if local_date(event.occurred_at, zone) != today:
            continue
        content_data = event.data.get("content")
        if not isinstance(content_data, dict) or content_data.get("completed") is not True:
            continue
        content = context.catalog.contents.get(content_data.get("content_id", ""))
        if content is None or content.title in seen_titles:
            continue
        seen_titles.add(content.title)
        clock = entry_clock(event.occurred_at, today, zone)
        lines.append(f"{clock} [已完成内容] {content.title}")
    return lines


def _trim_recent_memory(items: Sequence[str], max_chars: int) -> tuple[str, ...]:
    """@brief 从最新条目往前累计字符至不超过上限后恢复正序；单条超限时仅截断最新一条。"""
    if not items:
        return ()
    kept: list[str] = []
    total = 0
    for item in reversed(items):
        if total + len(item) <= max_chars:
            kept.append(item)
            total += len(item)
        else:
            if not kept:
                kept.append(item[:max_chars])
            break
    kept.reverse()
    return tuple(kept)
