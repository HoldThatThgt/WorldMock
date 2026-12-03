"""胃口文字的唯一出处与读它的纯函数：结果行短语、收货句与做完那一行的半句、饮料把「吃」换成「喝」、提示 Schema 的取值闭集、
收货事件的半句与做完供餐的事的结论序列（docs/design/06-agent.md「进度、待办与记忆」「今天条目」）。

期望的文字在这里逐字写出，不从生产表取。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import get_args

import pytest

from worldmock.agents.prompt import prompt_schemas
from worldmock.exchange_engine.definitions.types import PalateVerdict
from worldmock.simulation_engine.observation.wording.settled_text import meal_palates, receipt_palate, receipt_phrase
from worldmock.state.observation.labels import (
    PALATE_LIST_LIMIT,
    PALATE_ROW_PHRASES,
    PALATE_TAILS,
    palate_variants,
    palate_words,
)

#: 结果行的七个写法（四个原样写法与三个饮料写法；「尚未尝过」没有「吃」，饮料照用）。
ROW_VARIANTS = ("刚吃过有点腻", "刚喝过有点腻", "这家店最近吃得多", "这家店最近喝得多", "常吃顺口", "常喝顺口", "尚未尝过")
#: 半句的六个写法（不带前导「，」）。
TAIL_VARIANTS = ("连着吃有些腻了", "连着喝有些腻了", "这家店连着吃有些腻了", "这家店连着喝有些腻了",
                 "还是吃惯的老味道", "还是喝惯的老味道")
#: 每个结论在食品、零食（吃）与饮料（喝）上的半句。
EATEN_TAILS = {"fatigued": "连着吃有些腻了", "store_fatigued": "这家店连着吃有些腻了", "familiar": "还是吃惯的老味道"}
DRUNK_TAILS = {"fatigued": "连着喝有些腻了", "store_fatigued": "这家店连着喝有些腻了", "familiar": "还是喝惯的老味道"}


def test_row_phrases_and_half_sentences_are_exact():
    """两张表逐字等于设计的写法：结果行四个结论各一句，半句三个结论各一句；半句表的键恰是一份的胃口结论闭集，结果行
    表多一个只在结果行出现的 untried；派生的两个写法闭集按表序、去重。"""
    assert dict(PALATE_ROW_PHRASES) == {"fatigued": "刚吃过有点腻", "store_fatigued": "这家店最近吃得多",
                                        "familiar": "常吃顺口", "untried": "尚未尝过"}
    assert dict(PALATE_TAILS) == EATEN_TAILS
    assert set(PALATE_TAILS) == set(get_args(PalateVerdict))
    assert set(PALATE_ROW_PHRASES) == {*get_args(PalateVerdict), "untried"}
    assert palate_variants(PALATE_ROW_PHRASES) == ROW_VARIANTS
    assert palate_variants(PALATE_TAILS) == TAIL_VARIANTS
    assert not set(ROW_VARIANTS) & set(TAIL_VARIANTS)
    assert PALATE_LIST_LIMIT == 3


def test_drink_wording_replaces_eat_with_drink():
    """palate_words 只对饮料把「吃」换成「喝」：三句半句与三个结果行短语的饮料写法逐字成立，「尚未尝过」不变；食品、零食与
    食材包（品类 goods）原样。"""
    for verdict, text in EATEN_TAILS.items():
        assert palate_words(text, "drink") == DRUNK_TAILS[verdict]
        for category in ("meal", "snack", "goods"):
            assert palate_words(text, category) == text
    assert [palate_words(text, "drink") for text in PALATE_ROW_PHRASES.values()] == [
        "刚喝过有点腻", "这家店最近喝得多", "常喝顺口", "尚未尝过"]
    for category in ("meal", "snack", "goods"):
        assert [palate_words(text, category) for text in PALATE_ROW_PHRASES.values()] == [
            "刚吃过有点腻", "这家店最近吃得多", "常吃顺口", "尚未尝过"]


def test_schema_enums_are_the_phrase_variants():
    """提示 Schema 的取值闭集就是两张表派生的写法：搜索结果行（与个人助手卡片共用）的 palate 是七个结果行写法，进度层
    receipt 记录的 palate 是六个半句写法；两处都是可选键。"""
    row = prompt_schemas._SEARCH_ROW
    assert row["properties"]["palate"] == {"enum": list(ROW_VARIANTS)}
    assert "palate" not in row["required"]
    records = prompt_schemas.PROGRESS_LAYER_SCHEMA["properties"]["events"]["items"]["oneOf"]
    receipt = next(item for item in records if item["properties"]["type"] == {"const": "receipt"})
    assert receipt["properties"]["palate"] == {"enum": list(TAIL_VARIANTS)}
    assert "palate" not in receipt["required"]


@pytest.mark.parametrize("category", ["meal", "snack", "drink"])
def test_receipt_palate_reads_the_receipt_verdict(category):
    """食品、零食、饮料的收货：三个结论各给出对应的半句（饮料写「喝」），结论为空时没有半句；品类 goods 的收货不带 palate
    键，也不读它。"""
    expected = DRUNK_TAILS if category == "drink" else EATEN_TAILS
    for verdict, text in expected.items():
        palate = {"verdict": verdict, "provided": 0.06, "applied": 0.0}
        assert receipt_palate({"category": category, "palate": palate}) == {"palate": text}
    assert receipt_palate({"category": category, "palate": None}) == {}
    assert receipt_palate({"category": "goods"}) == {}


def test_receipt_phrase_appends_the_half_sentence():
    """收货句带 palate 时在品质之后接「，」加半句；不带时与改动前逐字相同。"""
    fields = {"store": "四季便利", "product": "饭团", "quality": "好"}
    assert receipt_phrase(fields) == "四季便利 · 饭团：这份品质好"
    assert receipt_phrase({**fields, "palate": "连着吃有些腻了"}) == "四季便利 · 饭团：这份品质好，连着吃有些腻了"
    drink = {"store": "四季便利", "product": "柠檬茶", "quality": "中", "palate": "还是喝惯的老味道"}
    assert receipt_phrase(drink) == "四季便利 · 柠檬茶：这份品质中，还是喝惯的老味道"


def _progress(seq: int, activity_id: str, effects) -> SimpleNamespace:
    """一条本人 activity_progress：effects 为 None 时完成效果为空，为字符串时是带这个结论的胃口成员。"""
    if isinstance(effects, str):
        effects = {"food": {"tier": "meal", "provided": 600, "applied": 540.0, "efficiency": 0.9},
                   "relaxation_relief": None, "social_relief": None,
                   "palate": {"verdict": effects, "provided": 0.06, "applied": 0.06}}
    return SimpleNamespace(event_type="activity_progress", event_seq=seq, activity_id=activity_id,
                           data={"content": {"content_id": "cook", "completed": True, "completion_effects": effects}})


def test_meal_palates_read_in_batches_equal_one_read():
    """一串事件在每一个切分点分两批读（第二批以第一批的结果为 previous）与一次读完相同；结论按完成先后排，同一项活动
    相同的结论也各记一次；完成效果为空、胃口成员为空、没有 content 的进度事件与别的事件类型都跳过。"""
    without_palate = {"food": None, "relaxation_relief": {"tier": "low"}, "social_relief": None, "palate": None}
    stream = [
        _progress(1, "cook-1", "fatigued"),
        _progress(2, "rest-1", None),
        _progress(3, "rest-1", without_palate),
        SimpleNamespace(event_type="activity_progress", event_seq=4, activity_id="cook-1",
                        data={"activity": {"activity_id": "cook-1"}}),
        _progress(5, "cook-2", "familiar"),
        SimpleNamespace(event_type="environment_event", event_seq=6, activity_id="cook-1",
                        data={"content": {"completion_effects": {"palate": {"verdict": "familiar"}}}}),
        _progress(7, "cook-1", "familiar"),
        _progress(8, "cook-1", "fatigued"),
    ]
    whole = meal_palates(stream, {})
    assert whole == {"cook-1": ("fatigued", "familiar", "fatigued"), "cook-2": ("familiar",)}
    for cut in range(len(stream) + 1):
        assert meal_palates(stream[cut:], meal_palates(stream[:cut], {})) == whole
    previous = {"cook-1": ("fatigued",)}
    assert meal_palates([], previous) == previous and meal_palates([], previous) is not previous
