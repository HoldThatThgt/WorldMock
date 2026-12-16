"""@brief 宿主侧人设层由统一静态 Role 深拷贝构建，整次运行逐字节不变。

统一静态 Role 由 worldmock.configuration.persona.role.compile_persona_role 确定性编译，
在生活决策、零点计划、日回顾与个人助手子会话四处逐字节共享，不包含任何宿主运行时超参或钟点锚点；
收尾写下的看法与偏好不进人设层：当天以「看法·对象：」写在记忆层「今天」的条目里，过了零点只在回顾里。
relationship 看法可写的对象来自统一 Role 关系名，以及观察私有证据 persona_views 里已有关系看法的人物。
规则见 docs/design/06-agent.md「提示与工具」。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any

from worldmock.configuration.persona.role import (
    known_persons_from_role,
    require_role_within_budget,
)


def persona_layer(role: Mapping[str, Any]) -> dict[str, Any]:
    """@brief 深拷贝统一静态 Role 字典作为人设层输出，保持键序与内容整次运行逐字节不变，超限时拒绝不截断。

    @param role 由 compile_persona_role 编译的统一静态 Role 字典
    @return 深拷贝后的人设层 JSON 对象
    @exception RenderBudgetExceededError 统一静态 Role 超出 2000 汉字预算上限
    """
    layer = copy.deepcopy(dict(role))
    require_role_within_budget(layer)
    return layer


def known_persons(role: Mapping[str, Any], relationship_names: Sequence[str]) -> frozenset[str]:
    """@brief relationship 记忆可写的对象只来自统一 Role 关系名或已经形成的关系看法。

    @param role 由 compile_persona_role 编译的统一静态 Role 字典
    @param relationship_names 观察私有证据 persona_views 里已有关系看法的人物名称序列
    @return 允许写入 relationship 看法的人物名称冻结集合
    """
    return frozenset(known_persons_from_role(role)) | frozenset(relationship_names)
