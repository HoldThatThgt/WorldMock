"""@brief 统一静态 Role 渲染与格式：确定性、<= 4000 汉字、十六种口味档位与四档冲动敏感度定性句及 MEMORY.md 身份行。"""

from __future__ import annotations

import pytest

from tests.profile.conftest import make_persona, make_role
from worldmock.agents.prompt.life_persona import persona_layer
from worldmock.agents.prompt.prompt_schemas import validate_layer
from worldmock.configuration.persona import role as role_module
from worldmock.configuration.persona.role import (
    CLOSENESS_TEXTS,
    PERSONA_ROLE_HANZI_BUDGET,
    RenderBudgetExceededError,
    compile_persona_role,
    count_hanzi,
    format_role_markdown,
    require_persona_role_within_budget,
    role_hanzi_count,
)

#: 重样厌倦度与熟店依恋度各四档定性中文句（独立于生产表逐字核对）。
_REPEAT_FATIGUE_CELLS = {
    "none": "天天吃也不腻",
    "low": "连吃两天，只在吃完当晚不想再吃同款；连吃四天，第五天中午还腻，歇一天就好",
    "medium": "吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好",
    "high": "吃一顿，第二天还腻；连吃两天，后面两天都腻",
}
_FAMILIAR_ATTACHMENT_CELLS = {
    "none": "吃多少回都不算常吃的",
    "low": "一两天吃一回、每回品质都好，吃上八九回才算常吃；一周只吃一回养不成",
    "medium": "每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月",
    "high": "品质好的吃上两回就认准；连吃十天后停下，大约还记五十天",
}
_IMPULSE_SENSITIVITY_CELLS = {
    "none": "买非刚需的东西一贯冷静克制，看再多相关内容也不会心头一热冲动拍板",
    "low": "对喜欢的物件或活动会放在心上惦记，但花钱很克制，只有惦记很久又赶上快截止且花费不高时才会破例拿下",
    "medium": "对长期喜欢的事物会越看越惦记；遇上大件仍会权衡预算缓一缓，但赶上心仪现场窗口或烦闷时碰到负担得起的心头好会爽快拿下",
    "high": "容易被反复刷到的喜爱事物勾起心瘾，越看越心痒；兴头上来或烦闷想解压时，哪怕单价不低也常顺着心意果断拍板",
}


def test_role_and_markdown_render_are_deterministic():
    """同一人物两次编译 Role 与生成身份 Markdown 行逐字一致。"""
    persona = make_persona()
    first = compile_persona_role(persona)
    second = compile_persona_role(persona)
    assert first == second
    assert format_role_markdown(first) == format_role_markdown(second)


def test_role_within_hanzi_budget():
    """夹具人物的统一 Role 汉字数严格在 4000 汉字上限内。"""
    role = make_role()
    assert 0 < role_hanzi_count(role) <= PERSONA_ROLE_HANZI_BUDGET


def test_format_role_markdown_carries_three_dimensions_and_omits_optional_empty_sections():
    """MEMORY.md 身份段包含三维内容；可选 constitution/mobility/relationships 为空时不输出冗余空行。"""
    full_lines = format_role_markdown(make_role())
    joined = "\n".join(full_lines)
    assert "林舟" in joined and "32岁" in joined and "产品经理" in joined
    assert "母亲" in joined and "很亲近" in joined and "拼高达模型" in joined
    minimal_role = make_role(
        physiology={"constitution": None},
        sociology={"mobility": None, "relationships": []},
    )
    minimal_lines = format_role_markdown(minimal_role)
    assert len(minimal_lines) < len(full_lines)
    assert all(line.strip() for line in minimal_lines)


def test_every_tier_pair_renders_its_two_sentences():
    """十六种口味档位组合：Role psychology.palate_style 与校验后的人设层逐字等于四档定性句，不泄漏档位英文名。"""
    for repeat_fatigue, fatigue_text in _REPEAT_FATIGUE_CELLS.items():
        for familiar_attachment, attachment_text in _FAMILIAR_ATTACHMENT_CELLS.items():
            persona = make_persona(psychology={"drives": {
                "repeat_fatigue": repeat_fatigue,
                "familiar_attachment": familiar_attachment,
            }})
            role = compile_persona_role(persona)
            layer = persona_layer(role)
            validate_layer(layer)
            assert layer["psychology"]["palate_style"] == {
                "repeat_fatigue": fatigue_text,
                "familiar_attachment": attachment_text,
            }
            markdown = "\n".join(format_role_markdown(role))
            assert fatigue_text in markdown and attachment_text in markdown


def test_every_impulse_sensitivity_tier_renders_its_sentence():
    """四档冲动敏感度：Role psychology.impulse_style、人设层与 MEMORY.md 身份行逐字等于对应定性中文句。"""
    for level, expected_text in _IMPULSE_SENSITIVITY_CELLS.items():
        persona = make_persona(psychology={"drives": {"impulse_sensitivity": level}})
        role = compile_persona_role(persona)
        layer = persona_layer(role)
        validate_layer(layer)
        assert layer["psychology"]["impulse_style"] == expected_text
        markdown = "\n".join(format_role_markdown(role))
        assert f"消费冲动：{expected_text}" in markdown


def test_over_budget_role_raises_honestly(monkeypatch):
    """超 4000 汉字预算是输入侧问题：如实抛 RenderBudgetExceededError，绝不静默截断。"""
    monkeypatch.setattr(role_module, "PERSONA_ROLE_HANZI_BUDGET", 10)
    with pytest.raises(RenderBudgetExceededError, match="exceeds budget"):
        require_persona_role_within_budget(make_persona())


def test_closeness_bands_render():
    """Granovetter 三档亲密度在 Role 与身份行中映射为唯一中文词。"""
    assert dict(CLOSENESS_TEXTS) == {"strong": "很亲近", "moderate": "一般", "weak": "疏远"}
    for key, label in CLOSENESS_TEXTS.items():
        role = make_role(sociology={"relationships": [
            {"person": "测试联系人", "role": "邻居", "closeness": key, "channels": ["微信"]},
        ]})
        assert role["sociology"]["relationships"][0]["closeness"] == label
        assert label in "\n".join(format_role_markdown(role))


def test_count_hanzi_counts_only_cjk():
    """count_hanzi 仅统计 CJK 基本区汉字。"""
    assert count_hanzi("中文abc123，。") == 2
