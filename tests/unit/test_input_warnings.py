"""@brief 两种运行输入警告与清单冻结边界的纯函数合同。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.life.persona_inputs import persona_with
from worldmock.foundation.errors import IntegrityError
from worldmock.configuration.inputs.warnings import (
    INPUT_WARNING_CODES,
    content_empty_warnings,
    frozen_input_warnings,
    location_name_warnings,
    suspicious_name_patterns,
)

#: 没有任何 app 绑定内容的目录。
EMPTY = SimpleNamespace(contents={})


def _psychology(apps: list[str], coping: str = "拼高达模型") -> dict:
    """只换 apps 与 coping 的心理区块：不通过内容题材触发缺内容警告。"""
    return {
        "adaptations": {"coping": coping},
        "preferences": {"apps": apps},
    }


def test_the_warning_code_set_is_the_closed_two() -> None:
    """闭集恰为两个码：与模型抽取、覆盖率和作息覆盖有关的四个码随它们一起删除。"""
    assert INPUT_WARNING_CODES == ("CONTENT_EMPTY_WITH_MEDIA_TASTES", "LOCATION_NAME_SUSPICIOUS")


def test_empty_content_warns_for_apps_and_coping_only() -> None:
    """没有 app 绑定内容时，人设表的 apps 与带「看、刷、听」的 coping 发警告，内容题材不参与。"""
    persona = persona_with(agent_id=5, psychology=_psychology(["哔哩哔哩", "钉钉"], "压力大时刷知乎长文"))
    warnings = content_empty_warnings(persona, EMPTY)
    assert [(item["code"], item["agent_id"]) for item in warnings] == [("CONTENT_EMPTY_WITH_MEDIA_TASTES", 5)]
    assert warnings[0]["details"] == {"apps": ["哔哩哔哩", "钉钉"], "coping": ["压力大时刷知乎长文"]}
    assert warnings[0]["message"] == (
        "No app has bound content, but the persona mentions media use: "
        "apps [哔哩哔哩, 钉钉], coping [压力大时刷知乎长文]."
    )
    bound = SimpleNamespace(contents={"content": SimpleNamespace(app_ids=("douyin",))})
    assert content_empty_warnings(persona, bound) == []
    quiet = persona_with(psychology=_psychology(["钉钉"], "安静发呆"))
    assert content_empty_warnings(quiet, EMPTY)[0]["details"] == {"apps": ["钉钉"], "coping": []}
    assert "coping [none]" in content_empty_warnings(quiet, EMPTY)[0]["message"]


@pytest.mark.parametrize("app_name", ["QQ音乐", "小宇宙", "Steam", "任意应用偏好"])
def test_every_declared_app_preference_warns_when_no_content_is_bound(app_name) -> None:
    """偏好里写的 apps 本身就是媒体应用偏好，不由标签或动词词表筛掉。"""
    warnings = content_empty_warnings(persona_with(psychology=_psychology([app_name], "拼高达模型")), EMPTY)
    assert [item["code"] for item in warnings] == ["CONTENT_EMPTY_WITH_MEDIA_TASTES"]
    assert warnings[0]["details"] == {"apps": [app_name], "coping": []}


def test_content_empty_warning_does_not_infer_media_from_other_prose() -> None:
    """没有 apps 且 coping 不含媒体动词时，preferences.content 与其他字段不触发缺内容警告。"""
    persona = persona_with(psychology=_psychology([], "散步或拼高达模型"))
    assert content_empty_warnings(persona, EMPTY) == []


def test_suspicious_display_names_are_reported_only_for_coordinates_and_identifiers() -> None:
    """LOCATION_NAME_SUSPICIOUS：带经纬度的显示名逐个警告；「7-Eleven（日常采买）」这类名字与普通店名不算。"""
    business = {f"location-{value}": "客户园区（东经121.5°、北纬31.2°）" for value in range(11)}
    locations = [SimpleNamespace(location_id=key, name=name) for key, name in business.items()]

    warnings = location_name_warnings(SimpleNamespace(locations={item.location_id: item for item in locations}))

    assert len(warnings) == 11 and {item["code"] for item in warnings} == {"LOCATION_NAME_SUSPICIOUS"}
    assert all(item["agent_id"] is None and "东经" in item["details"]["name"]
               and item["details"]["patterns"] == ["coordinates"] for item in warnings)
    white_collar = {"store": "7-Eleven（日常采买）", "home": "家", "office": "公司"}
    assert location_name_warnings(SimpleNamespace(locations={key: SimpleNamespace(location_id=key, name=name)
                                                             for key, name in white_collar.items()})) == []
    assert suspicious_name_patterns("便利店（31.2, 121.5）") == ["coordinates"]
    assert suspicious_name_patterns("星巴克-sim-01") == ["identifier"]
    assert suspicious_name_patterns("客户园区 task-client-a") == ["identifier"]
    assert suspicious_name_patterns("poi-node-1（东经121.5°）") == ["coordinates", "identifier"]
    for plain in ("7-Eleven（日常采买）", "星巴克（浦东南路 855 号）", "e-bike 租赁点", "增庆菜馆（炒菜.拌菜.盖饭）"):
        assert suspicious_name_patterns(plain) == []


def test_frozen_warnings_keep_the_closed_shape_and_null_means_not_computed() -> None:
    """冻结前校验：闭集形状原样通过，None 保持 None（引擎直驱没有计算警告），未知码或多余键即内部合同违约。"""
    warning = content_empty_warnings(persona_with(), EMPTY)[0]
    assert frozen_input_warnings([warning]) == [warning]
    assert frozen_input_warnings(None) is None and frozen_input_warnings([]) == []
    with pytest.raises(IntegrityError, match="closed warning shape"):
        frozen_input_warnings([{**warning, "code": "SOMETHING_ELSE"}])
    with pytest.raises(IntegrityError, match="closed warning shape"):
        frozen_input_warnings([{**warning, "extra": True}])


@pytest.mark.parametrize("code", ["CARD_FIELD_OVERRIDDEN", "CARD_FIELD_CONFLICT", "PERSONA_AGREEMENT_LOW",
                                  "COVERAGE_BELOW_THRESHOLD", "TASTE_GENRES_UNMATCHED"])
def test_deleted_warning_codes_are_rejected_at_manifest_boundary(code) -> None:
    """清单冻结边界拒绝已删除的警告码：作息覆盖的两个、抽取一致性、覆盖率，以及更早退役的码。"""
    warning = content_empty_warnings(persona_with(), EMPTY)[0]
    with pytest.raises(IntegrityError, match="closed warning shape"):
        frozen_input_warnings([{**warning, "code": code}])
