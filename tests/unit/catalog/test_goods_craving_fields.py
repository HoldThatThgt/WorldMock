"""商品售卖窗口 sale_window 与内容线索词 cue_keywords 的模型、目录索引与准入校验。"""

import pytest
from pydantic import ValidationError

from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows
from worldmock.resource_engine.catalog.loader import load_catalog, validate_catalog_files
from worldmock.resource_engine.catalog.models import Goods, SaleWindow
from worldmock.resource_engine.registration.errors import RegistrationError


@pytest.fixture
def root(tmp_path):
    return copy_environment(tmp_path / "input")


def _update_goods(root, goods_id: str, update: dict) -> None:
    rows = catalog_rows(root, "merchant-catalog.jsonl")
    for row in rows:
        if row["goods_id"] == goods_id:
            row.update(update)
            break
    write_catalog_rows(root, "merchant-catalog.jsonl", rows)


def test_sale_window_validation_and_epoch_conversion():
    """合法售卖窗口可只写一端或同时写两端；格式错误、非法日期、starts >= ends 或显式 null 均被拒绝。"""
    win = SaleWindow(starts="2026-01-06T10:00", ends="2026-01-08T22:00")
    assert win.starts_epoch("Asia/Shanghai") < win.ends_epoch("Asia/Shanghai")
    assert SaleWindow(starts="2026-01-06T10:00").ends_epoch("Asia/Shanghai") is None
    assert SaleWindow(ends="2026-01-08T22:00").starts_epoch("Asia/Shanghai") is None

    for bad in (
        {},
        {"starts": None},
        {"ends": None},
        {"starts": "2026-01-06 10:00"},
        {"starts": "2026-02-30T10:00"},
        {"starts": "2026-01-06T10:00", "ends": "2026-01-06T10:00"},
        {"starts": "2026-01-07T10:00", "ends": "2026-01-06T10:00"},
    ):
        with pytest.raises(ValidationError):
            SaleWindow.model_validate(bad)


def test_goods_cue_keywords_and_sale_window_model_validation():
    """cue_keywords 限制长度、数量与大小写不敏感去重，拒绝显式 null。"""
    base = {"goods_id": "g-1", "name": "黑胶唱片", "category": "goods", "price_fen": 19900, "app_ids": ["bilibili"]}
    ok = Goods.model_validate({
        **base,
        "sale_window": {"starts": "2026-01-06T10:00", "ends": "2026-01-10T20:00"},
        "cue_keywords": ["黑胶", "LiveHouse"],
    })
    assert ok.cue_keywords == ("黑胶", "LiveHouse")

    for bad in (
        {"sale_window": None},
        {"cue_keywords": None},
        {"cue_keywords": ["a"]},
        {"cue_keywords": [" 黑胶"]},
        {"cue_keywords": ["Live", "live"]},
        {"cue_keywords": [f"kw{i:02d}" for i in range(13)]},
    ):
        with pytest.raises(ValidationError):
            Goods.model_validate({**base, **bad})


def test_craving_fields_accepted_on_regular_goods_and_indexed_on_catalog(root):
    """非饮食非食材包商品可声明 sale_window 与 cue_keywords，并进入 Catalog.craving_goods。"""
    _update_goods(root, "online-notebook", {
        "sale_window": {"starts": "2026-01-06T10:00", "ends": "2026-01-09T22:00"},
        "cue_keywords": ["手账", "笔记本"],
    })
    validate_catalog_files(root / "catalog")
    catalog = load_catalog(root / "catalog", 7)
    assert "online-notebook" in catalog.craving_goods()
    assert "beef-noodles" not in catalog.craving_goods()
    assert catalog.goods["online-notebook"].cue_keywords == ("手账", "笔记本")
    assert catalog.goods["online-notebook"].sale_window is not None


@pytest.mark.parametrize("goods_id,field", [
    ("beef-noodles", {"sale_window": {"ends": "2026-01-08T22:00"}}),
    ("chips", {"cue_keywords": ["薯片测评"]}),
    ("lemon-tea", {"sale_window": {"starts": "2026-01-06T09:00"}}),
])
def test_food_goods_cannot_declare_sale_window_or_cue_keywords(root, goods_id, field):
    """饮食三类商品声明 sale_window 或 cue_keywords 在登记准入期以 ENVIRONMENT_KIND_INVALID 拒绝。"""
    _update_goods(root, goods_id, field)
    with pytest.raises(RegistrationError) as loaded:
        load_catalog(root / "catalog", 7)
    assert loaded.value.code == "ENVIRONMENT_KIND_INVALID"


def test_kit_goods_cannot_declare_sale_window_or_cue_keywords(root):
    """食材包商品声明 sale_window 或 cue_keywords 同样在登记准入期以 ENVIRONMENT_KIND_INVALID 拒绝。"""
    content_rows = catalog_rows(root, "content-catalog.jsonl")
    for row in content_rows:
        if row["content_id"] == "c-rest":
            row["consumes_state"] = "groceries"
            row["completion_effects"] = {"food": "meal"}
    write_catalog_rows(root, "content-catalog.jsonl", content_rows)
    write_catalog_rows(root, "callbacks.jsonl", [
        {"state": "groceries", "initial": 0, "cap": 1, "reset_on_goods": ["tissue"]},
    ])
    _update_goods(root, "tissue", {"cue_keywords": ["食材"]})
    with pytest.raises(RegistrationError) as loaded:
        load_catalog(root / "catalog", 7)
    assert loaded.value.code == "ENVIRONMENT_KIND_INVALID"
