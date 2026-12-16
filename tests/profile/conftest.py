"""@brief 统一静态 Role 与 PersonaConfig v6 测试共用工厂。"""

from __future__ import annotations

from typing import Any

from tests.life.persona_inputs import persona_with
from worldmock.configuration.inputs.models import PersonaConfig
from worldmock.configuration.persona.role import compile_persona_role


def make_persona(**overrides: Any) -> PersonaConfig:
    """@brief 由夹具人设表合并覆盖字段并经严格 PersonaConfig v6 校验。"""
    return persona_with(**overrides)


def make_role(**overrides: Any) -> dict[str, Any]:
    """@brief 从夹具人设表（可按区块覆盖）确定性编译统一静态 Role 字典。"""
    return compile_persona_role(persona_with(**overrides))
