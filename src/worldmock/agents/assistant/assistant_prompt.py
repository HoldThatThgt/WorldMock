"""@brief 个人助手子会话的系统提示词、严格工具说明、轻量处境用户消息构造与指纹计算。"""

from __future__ import annotations

import copy
from typing import Any

from worldmock.agents.prompt.narration import render_layer_json
from worldmock.agents.protocol.agent_loop import build_tool_schema
from worldmock.foundation.serialization import sha256_json
from worldmock.state.decisions.barrier import AssistantTaskSpec
from worldmock.state.interaction.assistant_requests import ASSISTANT_SESSION_MODELS

#: 个人助手子会话系统提示词：结合人物处境、多源只读检索与混合式 Fact Guard 提供参谋解答。
ASSISTANT_SYSTEM_PROMPT: str = (
    "你是数字人手机上的随身个人助手应用，在限定回合预算内结合用户的当下处境、过往记忆、"
    "客观数字足迹与实时环境目录回答开放性问题或延续多轮对话。\n"
    "1. 首条用户消息提供应用身份、对话轮次、历史轮次 prior_turns、人设基座 persona、"
    "即时环境 environment、待办概览 todo、可下单应用 open_apps、品类概览 category_overview 与本次提问 prompt。\n"
    "2. 需要回顾用户过往经历、日记回顾或人际与事物看法时调用 query_memories；"
    "需要盘点消费账单、地点停留、应用屏幕时长或活动统计时调用 query_footprints；"
    "需要挑选商品、核对实时价格运费与营业状态或查找去处时调用 search_goods、inspect_goods_offers 与 search_places"
    "（用户在途时实体门店与可达地点自动锚定此行目的地所在城市）。\n"
    "3. 只依据输入快照与工具返回的真实事实作答，严禁编造未查证的历史开销、商品、店铺、价格、运费、评分或营业状态。\n"
    "4. 单轮可以并行调用多个只读查询工具，最终必须单独调用一次 submit_assistant_reply 提交自然语言解答 reply、"
    "referenced_goods_ids（至多 10 项）与 referenced_place_ids（至多 10 项）。\n"
    "5. 纯复盘或规划问答无需推荐具体商品或地点时，referenced_goods_ids 与 referenced_place_ids 传空列表；"
    "一旦在解答中推荐具体商品或地点，必须将其真实编号填入对应引用列表由环境自动附上权威实时卡片，"
    "且 reply 正文只写可读名称与自然语言建议，严禁出现任何内部编号或八位以上十六进制标识符。\n"
    "6. 商品的 summary 只是目录概要卡片，不要把卡片未提及退换条款、售后细节或完整参数当成缺失风险去否决推荐；"
    "结合用户人设 psychology.impulse_style 与当下处境 environment.craving 客观给出建议并附上真实候选卡片，"
    "由用户自行决定是否入手。"
)

#: 个人助手子会话六个内部工具的用途说明。
ASSISTANT_TOOL_DESCRIPTIONS: dict[str, str] = {
    "query_memories": "按记忆类别、时间范围与可选关键词只读检索数字人已发布的今天条目、往日回顾及沉淀看法。",
    "query_footprints": "按消费账单、地点停留、应用使用时长或活动记录领域只读统计并分页查询数字人客观数字足迹。",
    "search_goods": "按多近义关键词与可选条件分页检索锚定城市门店及线上应用的可售商品。",
    "inspect_goods_offers": "批量试算候选商品的实时单价、运费、营业状态与履约送达报价。",
    "search_places": "按关键词或地点类别检索锚定城市地点、直达邻城枢纽与连续路网可达异地地点的营业时段及出行摘要。",
    "submit_assistant_reply": "提交面向数字人的自然语言参谋解答与经白名单核验的推荐商品及地点编号并结束子会话。",
}


def assistant_tools() -> list[dict[str, Any]]:
    """@brief 返回个人助手子会话六个严格原生工具 Schema 列表。"""
    return [
        build_tool_schema(name, ASSISTANT_TOOL_DESCRIPTIONS[name], model)
        for name, model in ASSISTANT_SESSION_MODELS.items()
    ]


def assistant_system_message() -> dict[str, str]:
    """@brief 构造个人助手子会话的 system 消息。"""
    return {"role": "system", "content": ASSISTANT_SYSTEM_PROMPT}


def assistant_user_message(task: AssistantTaskSpec) -> dict[str, str]:
    """@brief 组装个人助手子会话首条轻量处境 user 消息，经 render_layer_json 强制拦截内部禁键。"""
    payload: dict[str, Any] = {
        "app_name": task.app_name,
        "thread_turn": task.thread_turn,
        "new_chat": task.new_chat,
        "turn_budget": task.turn_budget,
        "prior_turns": [] if task.new_chat else [dict(item) for item in task.prior_turns],
        "persona": copy.deepcopy(task.persona_role),
        "environment": dict(task.environment_snapshot),
        "todo": dict(task.todo_snapshot),
        "open_apps": list(task.open_apps),
        "category_overview": dict(task.category_overview),
        "prompt": task.prompt,
    }
    return {"role": "user", "content": render_layer_json(payload)}


def assistant_prompt_sha256() -> str:
    """@brief 计算个人助手子会话系统提示词的确定性 SHA-256 指纹。"""
    return sha256_json({"assistant": ASSISTANT_SYSTEM_PROMPT})


def assistant_tool_schema_sha256() -> str:
    """@brief 计算个人助手子会话六个工具 Schema 的确定性 SHA-256 指纹。"""
    return sha256_json({"assistant_tool_schemas": assistant_tools()})
