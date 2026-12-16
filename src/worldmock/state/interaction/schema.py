"""@brief 共享状态与接口数据的独立定义。"""


from __future__ import annotations
from collections.abc import Callable
from typing import Annotated, Any
from pydantic import AfterValidator, BaseModel, ConfigDict, StrictStr
from worldmock.foundation.models import FrozenModel
from worldmock.state.logging import _LOGGER

__all__ = [
    "NonBlankWireStr",
    "ToolRequestModel",
    "deepseek_strict_schema",
    "purpose_only_schema",
]


def _require_non_blank(value: str) -> str:
    """@brief 要求线上工具字符串参数至少包含一个非空白字符，通过时原样返回。

    @param value 已通过严格字符串类型校验的参数值
    @return 未经改写的非空白原字符串
    """
    if not value.strip():
        _LOGGER.error("Tool request string parameter must not be blank")
        raise ValueError("A non-blank string matching the declared format is required.")
    return value


#: 线上工具 Schema 输出纯 string、本地严格拒绝空串与纯空白的共享字符串类型。
NonBlankWireStr = Annotated[str, StrictStr, AfterValidator(_require_non_blank)]


def purpose_only_schema(purpose: str | None = None) -> Callable[[dict[str, Any]], None]:
    """@brief 模型可见参数 Schema 的 description 只写用途（docs/design/06-agent.md「提示与工具」）。

    去掉类 docstring 派生的开发说明（规则只在系统层写一次，数量上限由 Schema 与本地校验执行），purpose 非空时写这一句；
    工具参数对象本身不写说明，用途只在工具的 description。用作 ConfigDict 的 json_schema_extra。
    """

    def apply(schema: dict[str, Any]) -> None:
        """@brief 就地替换一个对象 Schema 的 description。"""
        schema.pop("description", None)
        if purpose is not None:
            schema["description"] = purpose

    return apply


class ToolRequestModel(FrozenModel):
    """@brief 工具参数严格保持 JSON 类型，不影响其他领域输入。"""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True,
                              json_schema_extra=purpose_only_schema())


_DEEPSEEK_UNSUPPORTED_SCHEMA_KEYS = frozenset({
    "oneOf",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "default",
})


def _is_full_string_anchored(pattern: str) -> bool:
    """@brief 判断正则表达式是否显式以 ^ 开头且以未转义的 $ 结尾。"""
    if len(pattern) < 2 or not pattern.startswith("^") or not pattern.endswith("$"):
        return False
    body = pattern[:-1]
    trailing_backslashes = len(body) - len(body.rstrip("\\"))
    return trailing_backslashes % 2 == 0


def _validate_anchored_pattern(value: dict[str, Any], path: str) -> None:
    """@brief 拒绝未显式使用 ^...$ 全串锚定的线上工具 Schema 正则。"""
    if path.endswith(".properties") or "pattern" not in value:
        return
    pattern = value["pattern"]
    if not isinstance(pattern, str) or not _is_full_string_anchored(pattern):
        _LOGGER.error("DeepSeek strict schema uses unanchored pattern at %s: %r", path, pattern)
        raise ValueError(
            f"DeepSeek strict schema pattern at {path} must be full-string anchored with ^...$: {pattern!r}"
        )


def deepseek_strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """@brief 直接生成并核验 DeepSeek strict 接受的 Pydantic Schema。

    :param model: 唯一工具参数模型。
    :returns: 未经过删除或改写的模型验证 Schema。
    """
    schema = model.model_json_schema(mode="validation")
    _validate_deepseek_schema_node(schema, "$")
    return schema


def _validate_deepseek_schema_node(value: Any, path: str) -> None:
    """@brief 递归拒绝服务端不支持、未全串锚定正则或对象字段不完整的 Schema。"""
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_deepseek_schema_node(item, f"{path}[{index}]")
        return
    if not isinstance(value, dict):
        return
    unsupported = sorted(set(value) & _DEEPSEEK_UNSUPPORTED_SCHEMA_KEYS)
    if unsupported:
        _LOGGER.error("DeepSeek strict schema uses unsupported keys at %s: %s", path, unsupported)
        raise ValueError(f"DeepSeek strict schema uses unsupported keys at {path}: {unsupported}")
    _validate_anchored_pattern(value, path)
    if value.get("type") == "object":
        _validate_deepseek_object(value, path)
    for key, item in value.items():
        _validate_deepseek_schema_node(item, f"{path}.{key}")


def _validate_deepseek_object(value: dict[str, Any], path: str) -> None:
    """@brief 要求每个对象封闭且全部属性显式必填。"""
    properties = value.get("properties")
    required = value.get("required")
    if not isinstance(properties, dict) or set(required or []) != set(properties):
        _LOGGER.error("DeepSeek strict object properties are not all required at %s", path)
        raise ValueError(f"DeepSeek strict object properties are not all required at {path}")
    if value.get("additionalProperties") is not False:
        _LOGGER.error("DeepSeek strict object is not closed at %s", path)
        raise ValueError(f"DeepSeek strict object is not closed at {path}")
