"""固定商品品类公开标签与退役字段的验证。"""

import pytest
from typing import get_args
from worldmock.exchange_engine.definitions import types
from worldmock.exchange_engine.definitions.types import (
    GOODS_CATEGORY_LABELS, GoodsCategory, PalateVerdict, TasteFeeling)


def test_exact_four_categories_and_public_labels():
    assert get_args(GoodsCategory) == ("snack", "meal", "drink", "goods")
    assert dict(GOODS_CATEGORY_LABELS) == {
        "snack": "零食", "meal": "食品", "drink": "饮料", "goods": "商品"}
    with pytest.raises(TypeError):
        GOODS_CATEGORY_LABELS["goods"] = "daily"


def test_taste_feelings_and_palate_verdicts_are_closed_sets():
    """口味表一行的感觉只有腻与顺口两种；一份的胃口结论只有这样东西腻了、这家店腻了、吃顺口了三种。"""
    assert get_args(TasteFeeling) == ("fatigued", "familiar")
    assert get_args(PalateVerdict) == ("fatigued", "store_fatigued", "familiar")


@pytest.mark.parametrize("retired", ["ActionCategory", "AppUseManner", "AppPurpose", "CommunicationMode",
                                     "MANNER_DEVICE", "START_ACTIVITY_ACTIONS", "GOODS_CATEGORY_STORE_KINDS"])
def test_retired_inference_tables_have_no_compatibility_export(retired):
    assert not hasattr(types, retired)
