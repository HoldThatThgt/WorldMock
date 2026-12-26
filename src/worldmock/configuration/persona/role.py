"""@brief 统一静态 Role 的确定性编译、汉字预算校验、MEMORY.md 排版与已知人物白名单提取。

本模块仅依赖标准库与 worldmock.configuration.inputs.models，是全仓统一静态 Role 与 CJK 基本区汉字预算的唯一事实来源。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import logging
from types import MappingProxyType
from typing import Any

from worldmock.configuration.inputs.models import PersonaConfig

_LOGGER = logging.getLogger(__name__)

#: 统一静态 Role 的 CJK 基本区汉字上限，超限纯加载即拒，绝不截断。
PERSONA_ROLE_HANZI_BUDGET: int = 4000

#: 重样厌倦度四档定性中文句表（档位名与数值不进提示）。
REPEAT_FATIGUE_TEXTS: Mapping[str, str] = MappingProxyType({
    "none": "天天吃也不腻",
    "low": "连吃两天，只在吃完当晚不想再吃同款；连吃四天，第五天中午还腻，歇一天就好",
    "medium": "吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好",
    "high": "吃一顿，第二天还腻；连吃两天，后面两天都腻",
})

#: 熟店依恋度四档定性中文句表（档位名与数值不进提示）。
FAMILIAR_ATTACHMENT_TEXTS: Mapping[str, str] = MappingProxyType({
    "none": "吃多少回都不算常吃的",
    "low": "一两天吃一回、每回品质都好，吃上八九回才算常吃；一周只吃一回养不成",
    "medium": "每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月",
    "high": "品质好的吃上两回就认准；连吃十天后停下，大约还记五十天",
})

#: 冲动敏感度四档定性中文句表（档位名与数值不进提示）。
IMPULSE_SENSITIVITY_TEXTS: Mapping[str, str] = MappingProxyType({
    "none": "买非刚需的东西一贯冷静克制，看再多相关内容也不会心头一热冲动拍板",
    "low": "对喜欢的物件或活动会放在心上惦记，但花钱很克制，只有惦记很久又赶上快截止且花费不高时才会破例拿下",
    "medium": "对长期喜欢的事物会越看越惦记；遇上大件仍会权衡预算缓一缓，但赶上心仪现场窗口或烦闷时碰到负担得起的心头好会爽快拿下",
    "high": "容易被反复刷到的喜爱事物勾起心瘾，越看越心痒；兴头上来或烦闷想解压时，哪怕单价不低也常顺着心意果断拍板",
})

#: Granovetter 三档社会关系亲密度的中文映射表。
CLOSENESS_TEXTS: Mapping[str, str] = MappingProxyType({
    "strong": "很亲近",
    "moderate": "一般",
    "weak": "疏远",
})

#: 自由日睡眠中点折算后（>=16 减 24）的四档定性昼夜节律子句，不含任何数字。
_CHRONOTYPE_CLAUSES: tuple[tuple[float, str], ...] = (
    (3.25, "作息偏早睡早起，入夜较早犯困，清晨醒得早"),
    (4.5, "作息居中规律，常在午夜前后入睡、早晨起床"),
    (6.25, "作息偏晚睡晚起，傍晚到前半夜精神清醒，常在凌晨入睡、上午晚些起床"),
)
_LATE_CHRONOTYPE_CLAUSE: str = "作息明显偏晚，前半夜到凌晨仍清醒，常在深更入睡、临近中午起床"

#: 每日睡眠需要量的三档定性时长子句，不含任何数字。
_SHORT_NEED_CLAUSE: str = "日常睡眠时长偏短，睡够即可恢复精力"
_MODERATE_NEED_CLAUSE: str = "日常睡眠时长适中，睡够即醒不必多睡"
_LONG_NEED_CLAUSE: str = "日常需要较充足的睡眠时长才能睡饱"

#: 统一静态 Role 生理层作息习惯的十二项封闭定性中文句元组。
SLEEP_STYLE_TEXTS: tuple[str, ...] = tuple(
    f"{chronotype}；{need}"
    for chronotype in (*(text for _, text in _CHRONOTYPE_CLAUSES), _LATE_CHRONOTYPE_CLAUSE)
    for need in (_SHORT_NEED_CLAUSE, _MODERATE_NEED_CLAUSE, _LONG_NEED_CLAUSE)
)

__all__ = [
    "CLOSENESS_TEXTS",
    "FAMILIAR_ATTACHMENT_TEXTS",
    "IMPULSE_SENSITIVITY_TEXTS",
    "PERSONA_ROLE_HANZI_BUDGET",
    "REPEAT_FATIGUE_TEXTS",
    "RenderBudgetExceededError",
    "SLEEP_STYLE_TEXTS",
    "compile_persona_role",
    "compile_sleep_style",
    "count_hanzi",
    "format_role_markdown",
    "known_persons_from_role",
    "require_persona_role_within_budget",
    "require_role_within_budget",
    "role_hanzi_count",
]


class RenderBudgetExceededError(ValueError):
    """@brief 统一静态 Role 超出 4000 汉字预算上限：输入侧问题，不截断。"""


def count_hanzi(text: str) -> int:
    """@brief 统一汉字计数口径：只计 CJK 基本区字符（U+4E00 至 U+9FFF）。

    @param text 待统计文本
    @return CJK 基本区汉字个数
    """
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def _compile_psychology(persona: PersonaConfig) -> dict[str, Any]:
    """@brief 编译心理本体四个正交槽位：大五特质、特征适应、领域品味与口味定性句。"""
    psy = persona.psychology
    return {
        "traits": {
            "openness": psy.traits.openness,
            "conscientiousness": psy.traits.conscientiousness,
            "extraversion": psy.traits.extraversion,
            "agreeableness": psy.traits.agreeableness,
            "neuroticism": psy.traits.neuroticism,
        },
        "adaptations": {
            "values": psy.adaptations.values,
            "coping": psy.adaptations.coping,
        },
        "preferences": {
            "food": list(psy.preferences.food),
            "content": list(psy.preferences.content),
            "apps": list(psy.preferences.apps),
        },
        "palate_style": {
            "repeat_fatigue": REPEAT_FATIGUE_TEXTS[psy.drives.repeat_fatigue],
            "familiar_attachment": FAMILIAR_ATTACHMENT_TEXTS[psy.drives.familiar_attachment],
        },
        "impulse_style": IMPULSE_SENSITIVITY_TEXTS[psy.drives.impulse_sensitivity],
    }


def _compile_sociology(persona: PersonaConfig) -> dict[str, Any]:
    """@brief 编译社会本体五个固定键：职业、居住、可空出行、社交风格与社会关系。"""
    soc = persona.sociology
    return {
        "occupation": soc.occupation,
        "living_arrangement": soc.living_arrangement,
        "mobility": soc.mobility,
        "social_style": soc.social_style,
        "relationships": [
            {
                "person": item.person,
                "role": item.role,
                "closeness": CLOSENESS_TEXTS[item.closeness],
                "channels": list(item.channels),
            }
            for item in soc.relationships
        ],
    }


def compile_sleep_style(chronotype_midsleep: float, sleep_need_hours: float) -> str:
    """@brief 按自由日睡眠中点与每日睡眠需要量确定性编译定性作息习惯句（不含原值与数字）。

    @param chronotype_midsleep 自由日睡眠中点（自午夜起的小时数 [0, 24)）
    @param sleep_need_hours 每日基础睡眠需要量（小时 [7, 9]）
    @return SLEEP_STYLE_TEXTS 闭集内的定性中文作息习惯句
    """
    shifted = chronotype_midsleep - 24.0 if chronotype_midsleep >= 16.0 else chronotype_midsleep
    chronotype = next((text for bound, text in _CHRONOTYPE_CLAUSES if shifted < bound), _LATE_CHRONOTYPE_CLAUSE)
    if sleep_need_hours <= 7.25:
        need = _SHORT_NEED_CLAUSE
    elif sleep_need_hours < 8.25:
        need = _MODERATE_NEED_CLAUSE
    else:
        need = _LONG_NEED_CLAUSE
    return f"{chronotype}；{need}"


def compile_persona_role(persona: PersonaConfig) -> dict[str, Any]:
    """@brief 从三维静态本体确定性编译四阶段逐字节共享的统一静态 Role 字典。

    @param persona 已通过加载校验的人物配置模型
    @return 固定键序封闭结构的统一静态 Role 字典（不含物理超参原值、钟点锚点或内部身份）
    """
    phy = persona.physiology
    return {
        "layer": "人设层",
        "name": persona.name,
        "physiology": {
            "age": phy.age,
            "constitution": phy.constitution,
            "sleep_style": compile_sleep_style(phy.chronotype_midsleep, phy.sleep_need_hours),
        },
        "psychology": _compile_psychology(persona),
        "sociology": _compile_sociology(persona),
    }


def role_hanzi_count(role: Mapping[str, Any]) -> int:
    """@brief 统计统一静态 Role 除 layer 键外紧凑序列化后的 CJK 基本区汉字总数。

    @param role 编译后的统一静态 Role 字典
    @return 汉字总数
    """
    body = {key: value for key, value in role.items() if key != "layer"}
    return count_hanzi(json.dumps(body, ensure_ascii=False, separators=(",", ":")))


def require_role_within_budget(role: Mapping[str, Any]) -> None:
    """@brief 校验已编译的统一静态 Role 汉字总数不超过上限，超限时记录英文错误日志并拒绝。

    @param role 编译后的统一静态 Role 字典
    """
    count = role_hanzi_count(role)
    if count > PERSONA_ROLE_HANZI_BUDGET:
        _LOGGER.error("Persona role exceeds hanzi budget: %d > %d", count, PERSONA_ROLE_HANZI_BUDGET)
        raise RenderBudgetExceededError(
            f"persona role render exceeds budget: {count} hanzi > "
            f"{PERSONA_ROLE_HANZI_BUDGET} (input-side problem, not truncated)"
        )


def require_persona_role_within_budget(persona: PersonaConfig) -> dict[str, Any]:
    """@brief 编译统一静态 Role 并校验汉字总数不超过上限，超限时记录英文错误日志并拒绝。

    @param persona 已通过加载校验的人物配置模型
    @return 通过预算校验的统一静态 Role 字典
    """
    role = compile_persona_role(persona)
    require_role_within_budget(role)
    return role


def _optional_line(label: str, value: str | None) -> tuple[str, ...]:
    """@brief 可选字段非空时格式化为单句中文行，空值返回空元组。"""
    if value is None:
        return ()
    return (f"{label}：{value.rstrip('。')}。",)


def _traits_line(traits: Mapping[str, str]) -> str:
    """@brief 将大五人格五因子格式化为紧凑中文行。"""
    items = (
        f"开放性（{traits['openness']}）",
        f"尽责性（{traits['conscientiousness']}）",
        f"外倾性（{traits['extraversion']}）",
        f"宜人性（{traits['agreeableness']}）",
        f"神经质（{traits['neuroticism']}）",
    )
    return f"性格特质：{'；'.join(items)}。"


def _preferences_line(psychology: Mapping[str, Any]) -> str:
    """@brief 将领域品味与口味习惯格式化为紧凑中文行。"""
    prefs = psychology["preferences"]
    palate = psychology["palate_style"]
    parts: list[str] = []
    if prefs["food"]:
        parts.append(f"饮食{'、'.join(prefs['food'])}")
    if prefs["content"]:
        parts.append(f"内容{'、'.join(prefs['content'])}")
    if prefs["apps"]:
        parts.append(f"常用{'、'.join(prefs['apps'])}")
    parts.append(f"口味习惯：{palate['repeat_fatigue']}；{palate['familiar_attachment']}")
    parts.append(f"消费冲动：{psychology['impulse_style']}")
    return f"偏好与口味：{'；'.join(parts)}。"


def _relationships_line(relationships: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """@brief 社会关系非空时格式化为紧凑中文行，空列表返回空元组。"""
    if not relationships:
        return ()
    items = [
        f"{item['person']}（{item['role']}，{item['closeness']}，{'、'.join(item['channels'])}联系）"
        for item in relationships
    ]
    return (f"人际关系：{'、'.join(items)}。",)


def format_role_markdown(role: Mapping[str, Any]) -> tuple[str, ...]:
    """@brief 生成工作区 MEMORY.md「身份」段的紧凑中文行元组。

    @param role 编译后的统一静态 Role 字典
    @return 依次覆盖身份、可选体质与运动、特质、价值观与应对、偏好与口味、可选出行习惯、社交风格与可选关系的行元组
    """
    phy = role["physiology"]
    psy = role["psychology"]
    soc = role["sociology"]
    adapt = psy["adaptations"]
    return (
        f"{role['name']}，{phy['age']}岁，{soc['occupation']}，{soc['living_arrangement']}。",
        *_optional_line("体质与运动", phy["constitution"]),
        f"作息习惯：{phy['sleep_style']}。",
        _traits_line(psy["traits"]),
        f"价值观与应对：{adapt['values'].rstrip('。')}；压力时{adapt['coping'].rstrip('。')}。",
        _preferences_line(psy),
        *_optional_line("出行习惯", soc["mobility"]),
        f"社交风格：{soc['social_style'].rstrip('。')}。",
        *_relationships_line(soc["relationships"]),
    )


def known_persons_from_role(role: Mapping[str, Any]) -> tuple[str, ...]:
    """@brief 从统一静态 Role 提取已知社会关系对象的称谓白名单元组。

    @param role 编译后的统一静态 Role 字典
    @return 关系条目中各对象的 person 称谓元组
    """
    return tuple(item["person"] for item in role["sociology"]["relationships"])
