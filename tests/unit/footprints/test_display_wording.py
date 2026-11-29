"""显示写法的唯一 Python 实现：两种语言共读的用例文件、三句英文故障与冻结目录的严格行模型。"""

import json
import logging
import re

import pytest

from tests.data_paths import ENVIRONMENT_ROOT
from tests.footprints.display_fixtures import freeze_environment, sample_display_names
from worldmock.resource_engine.registration.errors import RegistrationError
from worldmock.resource_engine.catalog.loader import parse_catalog_model
from worldmock.resource_engine.catalog.models import App, Content, Goods, Location, TravelMethod
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.projections.presentation.display_wording import (
    activity_phrase,
    display_name,
    display_names,
    event_content_id,
    goods_items,
    phone_phrase,
)
from worldmock.recording_engine.validation.frozen_environment import frozen_display_names

#: 查看器的 Node 用例读同一份文件。
CASES = json.loads((ENVIRONMENT_ROOT.parent / "display-wording-cases.json").read_text(encoding="utf-8"))
#: 用例文件里五组目录行的键与各自的行模型，次序即 display_names 的入参次序。
_CATALOG_MODELS = (("apps", App), ("contents", Content), ("locations", Location), ("goods", Goods),
                   ("travel_methods", TravelMethod))


def _case_names():
    """用例文件 catalog 一组的目录行经登记时的行模型建出的名称表。"""
    catalog = CASES["catalog"]
    return display_names(*(tuple(parse_catalog_model(row, model) for row in catalog[key])
                           for key, model in _CATALOG_MODELS))


def _plain(names):
    """名称表写成用例文件 names 一组的形状。"""
    return {"apps": dict(names.apps), "goods": dict(names.goods), "locations": dict(names.locations),
            "travel_methods": dict(names.travel_methods),
            "contents": {key: {"title": value.title, "unit": value.unit} for key, value in names.contents.items()}}


def test_shared_cases_give_the_same_names_and_wording_as_the_viewer():
    """名称表等于 names；每条活动、每组事件和每条手机事件的写法等于期望；目录里没有的身份是带种类与身份的故障。"""
    names = _case_names()
    assert _plain(names) == CASES["names"]
    for case in CASES["activities"]:
        assert activity_phrase(names, case["snapshot"], case["content_ids"], case["orders"]) == case["text"], case
    for case in CASES["events"]:
        content_ids = [event_content_id(event["data"]) for event in case["events"]]
        snapshot = case["events"][0]["data"]["activity"]
        assert activity_phrase(names, snapshot, content_ids, {}) == case["text"], case["name"]
    for case in CASES["phone"]:
        assert phone_phrase(names, case["data"]) == case["text"], case["name"]
    for case in CASES["missing"]:
        expected = f"Displayed object is not registered in the frozen environment: {case['kind']} {case['identity']}"
        with pytest.raises(IntegrityError, match=f"^{re.escape(expected)}$"):
            activity_phrase(names, case["snapshot"], case["content_ids"], case["orders"])


def test_unregistered_identity_is_a_fault_with_an_english_log(caplog):
    """查不到的身份先写同文的英文错误日志再抛出，不返回任何降级文字；商品名列表把查名交给调用方的函数。"""
    names = sample_display_names()
    message = "Displayed object is not registered in the frozen environment: app douyin-lite"
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match=f"^{re.escape(message)}$"):
        display_name(names, "app", "douyin-lite")
    assert [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR][0] == message
    assert display_name(names, "location", "home") == "家"
    assert display_name(names, "travel_method", "walking") == "步行"
    assert goods_items(["tissue", "chips", "tissue"], lambda key: names.goods[key]) == ["薯片", "纸巾×2"]


def test_app_use_without_content_has_no_wording(caplog):
    """带 app 而内容身份为空的互动没有写法：空的内容身份与别的身份一样去查名称，查不到就是故障，先写同文的英文错误日志；
    不写成只有 app 名的「使用美团」。"""
    names = sample_display_names()
    snapshot = {"kind": "interact", "location_id": "home",
                "data": {"action": "interact", "app_id": "meituan", "content_id": None}}
    message = "Displayed object is not registered in the frozen environment: content None"
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match=f"^{re.escape(message)}$"):
        activity_phrase(names, snapshot, [event_content_id({"activity": snapshot})], {})
    assert [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR][0] == message


def test_unsupported_kind_and_missing_order_are_faults(caplog):
    """种类既没有专门写法也不在中文种类表里、购买活动的订单记录找不到：两句英文故障各自出现在日志和异常里。"""
    names = sample_display_names()
    unknown = {"kind": "levitate", "location_id": "home", "data": {}}
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match="^Unsupported activity kind for "
                                                                                "display: levitate$"):
        activity_phrase(names, unknown, [None], {})
    purchase = {"kind": "purchase", "location_id": "home", "data": {"order_ids": ["order-gone"]}}
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match="^Purchase activity has no recorded "
                                                                                "order: order-gone$"):
        activity_phrase(names, purchase, [None], {})
    logged = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert "Unsupported activity kind for display: levitate" in logged
    assert "Purchase activity has no recorded order: order-gone" in logged


def test_search_activity_phrase_formats_query_and_optional_app_and_rejects_missing_app(caplog):
    """搜索活动按 query 与可选 app_id 生成展示文案，未登记 app 时写入错误日志并抛出 IntegrityError。"""
    names = sample_display_names()
    unscoped = {"kind": "search", "location_id": "home", "data": {"action": "search", "query": "咖啡", "app_id": None}}
    scoped = {"kind": "search", "location_id": "home",
              "data": {"action": "search", "query": "咖啡", "app_id": "meituan"}}
    unknown = {"kind": "search", "location_id": "home",
               "data": {"action": "search", "query": "咖啡", "app_id": "no-such-app"}}
    assert activity_phrase(names, unscoped, [None], {}) == "搜索咖啡"
    assert activity_phrase(names, scoped, [None], {}) == "搜索咖啡（美团）"
    expected = "Displayed object is not registered in the frozen environment: app no-such-app"
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match=f"^{re.escape(expected)}$"):
        activity_phrase(names, unknown, [None], {})
    assert expected in [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]


def test_assistant_activity_phrase_formats_summary_and_rejects_missing_app_or_blank_prompt(caplog):
    """个人助手活动按 app 名与清洗/截断后的提问摘要生成「咨询…：…」，未登记 app 或空白提问抛 IntegrityError 并记日志。"""
    base = sample_display_names()
    names = type(base)(
        apps={**base.apps, "chatgpt": "ChatGPT"},
        contents=base.contents,
        locations=base.locations,
        goods=base.goods,
        travel_methods=base.travel_methods,
    )
    normal = {"kind": "assistant", "location_id": "home",
              "data": {"action": "assistant", "app_id": "chatgpt", "prompt": "  今晚吃什么\n好|推荐一下  "}}
    assert activity_phrase(names, normal, [None], {}) == "咨询ChatGPT：今晚吃什么 好｜推荐一下"
    long_prompt = {"kind": "assistant", "location_id": "home",
                   "data": {"action": "assistant", "app_id": "chatgpt", "prompt": "问" * 25}}
    assert activity_phrase(names, long_prompt, [None], {}) == "咨询ChatGPT：" + "问" * 24 + "…"

    unknown_app = {"kind": "assistant", "location_id": "home",
                   "data": {"action": "assistant", "app_id": "ghost-ai", "prompt": "你好"}}
    expected_app = "Displayed object is not registered in the frozen environment: app ghost-ai"
    with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match=f"^{re.escape(expected_app)}$"):
        activity_phrase(names, unknown_app, [None], {})
    assert expected_app in [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]

    for bad_prompt in ("", "   \n\t ", None):
        caplog.clear()
        bad_snap = {"kind": "assistant", "location_id": "home",
                    "data": {"action": "assistant", "app_id": "chatgpt", "prompt": bad_prompt}}
        with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match="^Assistant activity lacks prompt$"):
            activity_phrase(names, bad_snap, [None], {})
        assert "Assistant activity lacks prompt" in [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]


def test_frozen_rows_outside_the_current_row_models_are_refused(tmp_path):
    """摘要与字节数都对得上的冻结目录里，app 目录一行多一个字段：照登记时的行模型失败，原因带文件名与行号；
    同一份目录不改时读出的名称等于样例环境建出的名称。"""
    intact = freeze_environment(tmp_path / "intact")
    assert frozen_display_names(tmp_path / "intact", {"environment_assets": intact}) == sample_display_names()
    lines = (ENVIRONMENT_ROOT / "catalog" / "app-catalog.jsonl").read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[4])
    lines[4] = json.dumps({**row, "retired_field": 1}, ensure_ascii=False)
    altered = "".join(line + "\n" for line in lines).encode("utf-8")
    assets = freeze_environment(tmp_path / "altered", replaced={"catalog/app-catalog.jsonl": altered})
    with pytest.raises(RegistrationError, match=r"^ENVIRONMENT_KIND_INVALID: .* app-catalog\.jsonl:5 ") as raised:
        frozen_display_names(tmp_path / "altered", {"environment_assets": assets})
    assert "Extra inputs are not permitted" in str(raised.value)
