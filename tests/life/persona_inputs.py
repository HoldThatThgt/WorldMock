"""在冻结环境副本的 personas/ 下改人设表的字段，以及不落盘的人设表副本。"""

from collections.abc import Mapping, MutableMapping
import tomllib
from pathlib import Path

import tomlkit

from tests.data_paths import ENVIRONMENT_ROOT

#: 没有缺省值、缺了就拒绝加载的 PersonaConfig v7 必填字段（点分路径）；数组里的字段取第一项。
REQUIRED_PERSONA_FIELDS = (
    "schema_version", "agent_id", "name",
    "physiology", "physiology.age", "physiology.mass_kg", "physiology.chronotype_midsleep",
    "physiology.sleep_need_hours", "physiology.lunch_window", "physiology.dinner_window",
    "psychology",
    "psychology.drives", "psychology.drives.social_need_growth_per_hour",
    "psychology.drives.repeat_fatigue", "psychology.drives.familiar_attachment",
    "psychology.drives.impulse_sensitivity",
    "psychology.traits", "psychology.traits.openness", "psychology.traits.conscientiousness",
    "psychology.traits.extraversion", "psychology.traits.agreeableness", "psychology.traits.neuroticism",
    "psychology.adaptations", "psychology.adaptations.values", "psychology.adaptations.coping",
    "psychology.preferences", "psychology.preferences.food", "psychology.preferences.content",
    "psychology.preferences.apps",
    "sociology", "sociology.occupation", "sociology.living_arrangement",
    "sociology.home_location", "sociology.social_style",
    "sociology.relationships.0.person", "sociology.relationships.0.role",
    "sociology.relationships.0.closeness", "sociology.relationships.0.channels",
    "initial_state", "initial_state.location", "initial_state.balance_fen",
    "initial_state.energy_kcal", "initial_state.sleep_debt_hours",
    "initial_state.relaxation_need", "initial_state.social_need",
)

#: 合并字典时直接整体替换而不做键并集的嵌套表名。
_REPLACE_TABLES = frozenset({"weekly", "exceptions"})


def _normalize(value):
    """把嵌套元组递归转为列表，便于写入 TOML 与 JSON 字典。"""
    if isinstance(value, tuple):
        return [_normalize(item) for item in value]
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items()}
    return value


def _apply_updates(target: MutableMapping, values: Mapping) -> None:
    """递归合并人设更新：支持点分路径与嵌套表；值为 None 删除键，weekly/exceptions 整体替换。"""
    for name, value in values.items():
        if "." in name:
            set_field(target, name, value)
        elif value is None:
            target.pop(name, None)
        elif (
            name not in _REPLACE_TABLES
            and isinstance(value, Mapping)
            and isinstance(target.get(name), MutableMapping)
        ):
            _apply_updates(target[name], value)
        else:
            target[name] = _normalize(value)


def edit_persona(root: Path, mutate, filename: str = "persona_1.toml") -> Path:
    """用 mutate(document) 改环境副本的人设表（tomlkit 文档，保留 LF 与表结构），返回人设文件的路径。"""
    path = Path(root) / "personas" / filename
    document = tomlkit.parse(path.read_text(encoding="utf-8"))
    mutate(document)
    path.write_bytes(tomlkit.dumps(document).replace("\r\n", "\n").encode("utf-8"))
    return path


def declare(root: Path, **values) -> Path:
    """给环境副本的人设表写入顶层或嵌套区块字段：值为 None 表示删掉该键。"""
    return edit_persona(root, lambda document: _apply_updates(document, values))


def set_field(document, dotted: str, value) -> None:
    """按点分路径设置或删除（value 为 None）人设表里的一个键；数字段是数组下标。"""
    *parents, last = dotted.split(".")
    node = document
    for part in parents:
        node = node[int(part)] if part.isdigit() else node[part]
    if value is None:
        node.pop(last, None)
    else:
        node[last] = _normalize(value)


def drop_field(document, dotted: str) -> None:
    """按点分路径删掉人设表里的一个键；数字段是数组下标。"""
    *parents, last = dotted.split(".")
    node = document
    for part in parents:
        node = node[int(part)] if part.isdigit() else node[part]
    del node[last]


def persona_document(**values) -> dict:
    """夹具人设表的普通字典副本，支持顶层或嵌套区块字典合并，值为 None 表示删掉该键。"""
    document = tomllib.loads((ENVIRONMENT_ROOT / "personas" / "persona_1.toml").read_text(encoding="utf-8"))
    _apply_updates(document, values)
    return document


def persona_with(**values):
    """经真实严格模型校验的人设表：夹具人物按 values 合并更新后通过 PersonaConfig 校验。"""
    from worldmock.configuration.inputs.models import PersonaConfig

    return PersonaConfig.model_validate(persona_document(**values))
