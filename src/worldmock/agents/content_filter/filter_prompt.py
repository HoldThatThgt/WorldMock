"""@brief 按需内容过滤子会话的系统提示词、唯一严格工具定义、指纹计算与单批载荷构造。"""

from __future__ import annotations

import copy
from typing import Any

from worldmock.agents.protocol.agent_loop import build_tool_schema
from worldmock.foundation.serialization import sha256_json
from worldmock.state.decisions.content_filter import ContentFilterTaskSpec
from worldmock.state.interaction.content_filter_requests import (
    CONTENT_FILTER_TOOL,
    SubmitContentFilterRequest,
)

#: 按需内容过滤的固定中文系统提示，明确时间一致、因果防重、通道语义区分与闭集工具协议四项规则。
CONTENT_FILTER_SYSTEM_PROMPT: str = (
    "你是模拟环境后台的内容语义过滤器，负责在应用推送或人物打开内容应用时，"
    "对照当前日期时刻、通道模式、人物精简画像、既往事实、近期记忆与可选世界背景，"
    "从当批候选中筛出真实契合的内容标识。\n"
    "1. 时间一致性：对照 local_date、local_clock 与可选 world_context，"
    "严格淘汰尚未到来的未来事件、未来日程、过早出现的时事热榜或与当下时段明显冲突的内容。\n"
    "2. 因果前置与防重复：对照 prior_facts、recent_memory 与候选条目的 completed_rounds、"
    "position_seconds、repeatable，严格淘汰缺少必要前置经历的后续内容，"
    "以及已经完成且不应重复执行的一次性用户动作（如已完成过的删除或一次性办理操作）；"
    "persona_brief（含 constitution 静态体质倾向与长期偏好）仅代表人物常态特征，"
    "绝不能替代动态前置事件——凡候选内容默认当次已出现具体症状发作、"
    "已做过前序检索/下单/约定的后续动作，若 recent_memory、prior_facts "
    "或当前明确 intent 中无对应当次事实支撑，一律淘汰。"
    "recent_memory 仅用于核验上述客观因果前置与一次性动作防重；"
    "当 channel 为 interact 时，人物已主动决定打开本应用，严禁引用 recent_memory "
    "中人物早先写下的主观自述或收尾打算（如“先停音乐”“不再继续刷”“准备休息”）"
    "替人物否决当前新发起的打开请求（尤其是 intent 为空的休闲浏览）。\n"
    "3. 通道与模式语义区分："
    "当 channel 为 app_push 时，只放行平台会主动推送给用户的时效信息、日程临近提醒或常青内容推荐，"
    "凡属用户主动发起的操作或查询（如删除自己动态、查询打车上下客点、手动查日历等）一律淘汰，"
    "有合格条目时返回 mode 为 push 且 selected_ids 恰含 1 条，否则返回 mode 为 empty；"
    "当 channel 为 interact 时，结合 intent 与 self_note 判断："
    "若 intent 非空，属于目的性单次操作（人物打开应用时看不见目录具体标题清单，"
    "intent 是方向性主题或功能意向而非逐字标题匹配）："
    "只要当批候选在核心主题或功能用途上契合、满足时间与客观因果前置且不触发明确排除条件"
    "（如人物明说不看某类赛事或题材），就应选出最贴近的 1 条返回 mode 为 single"
    "（严禁因单曲/专辑/歌单载体差异、页面栏目名或颗粒度差半步而整批判空，亦严禁返回 browse）；"
    "仅当当批候选均与核心主题无关或违反硬性前置与排除条件时返回 mode 为 empty；"
    "若 intent 为空，属于休闲浏览，可返回 mode 为 single（恰含 1 条）、"
    "mode 为 browse（按顺序输出 1 至 5 条互不重复的已审短队列，不混入错时或主动工具类操作）或 mode 为 empty。\n"
    "4. 严格闭集工具协议：每次回复必须且仅调用一次 submit_content_filter；"
    "selected_ids 中每一项都必须逐字出自当前批次 candidates 的 content_id 且不得重复，"
    "严禁编造或跨批引用；reason 用简短中文说明筛选或淘汰的主要依据；"
    "本批没有合格条目时必须返回 mode 为 empty 且 selected_ids 为空列表，由系统决定重抽下一批或静默处理。"
)

#: 提交本批过滤结果的唯一原生工具纯中文用途句。
CONTENT_FILTER_TOOL_DESCRIPTION: str = "提交本批通过筛选的内容标识列表与播放模式。"


def content_filter_tool_definition() -> dict[str, Any]:
    """@brief 构造按需内容过滤唯一的严格原生工具 submit_content_filter 定义。

    @return 符合 DeepSeek strict 约束的函数工具定义字典
    """
    return build_tool_schema(
        CONTENT_FILTER_TOOL,
        CONTENT_FILTER_TOOL_DESCRIPTION,
        SubmitContentFilterRequest,
    )


def content_filter_prompt_sha256() -> str:
    """@brief 计算按需内容过滤系统提示词的确定性 SHA-256 指纹。

    @return 64 位小写十六进制 SHA-256 摘要
    """
    return sha256_json({"system": CONTENT_FILTER_SYSTEM_PROMPT})


def content_filter_tool_schema_sha256() -> str:
    """@brief 计算按需内容过滤唯一工具 Schema 列表的确定性 SHA-256 指纹。

    @return 64 位小写十六进制 SHA-256 摘要
    """
    return sha256_json([content_filter_tool_definition()])


def filter_user_payload(task: ContentFilterTaskSpec, batch_index: int) -> dict[str, Any]:
    """@brief 构造单批次约 1.5k tokens 的紧凑用户输入载荷字典。

    @param task 按需内容过滤任务规格
    @param batch_index 当前粗召回批次下标（0 起）
    @return 固定键序的单批次内容过滤输入字典
    """
    batch = task.candidate_batches[batch_index]
    return {
        "channel": task.channel,
        "app_name": task.app_name,
        "local_date": task.local_date,
        "local_clock": task.local_clock,
        "location_name": task.location_name,
        "in_transit": task.in_transit,
        "intent": task.intent,
        "self_note": task.self_note,
        "persona_brief": copy.deepcopy(task.persona_brief),
        "prior_facts": list(task.prior_facts),
        "recent_memory": list(task.recent_memory),
        "world_context": task.world_context,
        "batch_index": batch_index,
        "total_batches": len(task.candidate_batches),
        "candidates": [candidate.model_dump(mode="json") for candidate in batch],
    }
