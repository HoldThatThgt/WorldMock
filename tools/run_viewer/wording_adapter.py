"""@brief 容错显示写法适配：复用 display_wording.py 唯一实现并处理缺失素材与未登记对象。"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from worldmock.exchange_engine.definitions.constants import (
    WALKING_TRAVEL_METHOD_ID,
    WALKING_TRAVEL_METHOD_NAME,
)
from worldmock.recording_engine.projections.presentation.display_wording import (
    ContentName,
    DisplayNames,
    activity_phrase,
    display_name,
    phone_phrase,
)
from worldmock.state.observation.labels import ACTIVITY_KIND_LABELS, prompt_summary

from tools.run_viewer.models import SourceIdentity

#: 冻结目录素材定义：(素材键, 目标表名, 是否必需)。
_CATALOG_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("catalog/app-catalog.jsonl", "apps", True),
    ("catalog/content-catalog.jsonl", "contents", True),
    ("catalog/merchant-catalog.jsonl", "goods", True),
    ("catalog/location.jsonl", "locations", True),
    ("catalog/travel-method.jsonl", "travel_methods", False),
)
#: 查看器直接支持的手机事件步骤集合。
_KNOWN_FOREGROUND_STEPS = frozenset({"navigation", "ordering", "payment"})
#: 查看器直接支持的手机事件种类集合。
_KNOWN_PHONE_KINDS = frozenset({"app_foreground", "order_notification", "payment_notification"})
#: 拥有专门写法的活动种类集合。
_SPECIAL_ACTIVITY_KINDS = frozenset({"interact", "purchase", "search", "assistant", "travel"})


class _FaultTolerantMapping(Mapping[str, Any]):
    """@brief 容错名称映射：已登记对象原样返回，缺失键按查看器实例只记一次英文错误。"""

    def __init__(self, kind: str, data: Mapping[str, Any], reported_keys: set[str]) -> None:
        """@brief 绑定对象种类、底表映射与去重错误键集合。"""
        self._kind = kind
        self._data = dict(data)
        self._reported_keys = reported_keys

    def __contains__(self, key: object) -> bool:
        """@brief 始终返回 True，使 display_name 进入 __getitem__ 而非先抛异常。"""
        return True

    def __getitem__(self, key: Any) -> Any:
        """@brief 查询对象显示名；未登记时记录一次英文日志并返回占位名。"""
        if key in self._data:
            return self._data[key]
        identity_text = "null" if key is None else str(key)
        dedup_key = f"{self._kind}:{identity_text}"
        if dedup_key not in self._reported_keys:
            self._reported_keys.add(dedup_key)
            logging.error("Missing recorded object name: %s %s", self._kind, identity_text)
        text = f"名称缺失（{identity_text}）"
        if self._kind == "content":
            return ContentName(title=text, unit=text, series=False)
        return text

    def __iter__(self) -> Iterator[str]:
        """@brief 迭代底表已登记对象身份。"""
        return iter(self._data)

    def __len__(self) -> int:
        """@brief 返回底表已登记对象数量。"""
        return len(self._data)


@dataclass
class ViewerCatalog:
    """@brief 查看器冻结目录名称表与地点元数据容器。"""

    #: 复用 display_wording 的五表容错名称容器。
    names: DisplayNames
    #: 地点身份到原始地点目录行字典的映射。
    locations_by_id: dict[str, dict[str, Any]]
    #: 未能成功加载的目录素材键元组。
    missing_assets: tuple[str, ...]
    #: 当前目录实例内已报告过缺失的去重键集合。
    reported_keys: set[str] = field(default_factory=set)


def _parse_catalog_jsonl(raw: bytes, asset_key: str) -> list[dict[str, Any]] | None:
    """@brief 将目录字节严格解析为 JSON 对象行列表，忽略多余字段；失败记英文错误。"""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        logging.error("Frozen catalog file is unreadable: %s", asset_key)
        return None
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            logging.error("Frozen catalog file is unreadable: %s", asset_key)
            return None
        if not isinstance(item, dict):
            logging.error("Frozen catalog file is unreadable: %s", asset_key)
            return None
        rows.append(item)
    return rows


def _read_catalog_rows(
    root: Path, assets: Mapping[str, Any], spec: tuple[str, str, bool],
) -> list[dict[str, Any]] | None:
    """@brief 按运行清单登记的 sha256 与字节长度只读加载单份目录文件。"""
    asset_key, _, required = spec
    ref = assets.get(asset_key)
    if not isinstance(ref, Mapping):
        if not required:
            return []
        logging.error("Frozen catalog file is missing: %s", asset_key)
        return None
    sha256, size_bytes = ref.get("sha256"), ref.get("size_bytes")
    if not isinstance(sha256, str) or not sha256:
        logging.error("Frozen catalog file is missing: %s", asset_key)
        return None
    asset_path = root / "assets" / sha256
    if not asset_path.is_file() or asset_path.is_symlink():
        logging.error("Frozen catalog file is missing: %s", asset_key)
        return None
    try:
        raw = asset_path.read_bytes()
    except OSError:
        logging.error("Frozen catalog file is unreadable: %s", asset_key)
        return None
    if len(raw) != size_bytes:
        logging.error("Frozen catalog file size disagrees with the run manifest: %s", asset_key)
        return None
    return _parse_catalog_jsonl(raw, asset_key)


def _extract_tables(
    rows_by_table: Mapping[str, list[dict[str, Any]]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """@brief 由原始 JSONL 行构建五张名称字典与地点行索引。"""
    apps = {str(r["app_id"]): str(r["name"]) for r in rows_by_table["apps"]}
    contents: dict[str, ContentName] = {}
    for r in rows_by_table["contents"]:
        series_obj = r.get("series")
        has_series = isinstance(series_obj, Mapping)
        title = str(r["title"])
        unit = str(series_obj["title"]) if has_series else title
        contents[str(r["content_id"])] = ContentName(title=title, unit=unit, series=has_series)
    goods = {str(r["goods_id"]): str(r["name"]) for r in rows_by_table["goods"]}
    locations: dict[str, str] = {}
    locations_by_id: dict[str, dict[str, Any]] = {}
    for r in rows_by_table["locations"]:
        loc_id = str(r["location_id"])
        branch = r.get("branch_label")
        locations[loc_id] = str(r["name"]) if branch is None else f"{r['name']}（{branch}）"
        locations_by_id[loc_id] = dict(r)
    travel_methods = {WALKING_TRAVEL_METHOD_ID: WALKING_TRAVEL_METHOD_NAME}
    travel_methods.update({str(r["travel_method_id"]): str(r["name"]) for r in rows_by_table["travel_methods"]})
    return {
        "apps": apps,
        "contents": contents,
        "goods": goods,
        "locations": locations,
        "travel_methods": travel_methods,
    }, locations_by_id


def _load_single_table(
    root: Path, assets: Mapping[str, Any], spec: tuple[str, str, bool], missing: list[str],
) -> list[dict[str, Any]]:
    """@brief 读取单份目录并在字段缺损时按不可读容错记入缺失清单。"""
    asset_key, _, _ = spec
    rows = _read_catalog_rows(root, assets, spec)
    if rows is None:
        missing.append(asset_key)
        return []
    return rows


def load_viewer_catalog(identity: SourceIdentity) -> ViewerCatalog:
    """@brief 从运行或导出目录读取冻结目录素材并构造容错 ViewerCatalog。"""
    raw_assets = identity.run_manifest.get("environment_assets")
    assets = raw_assets if isinstance(raw_assets, Mapping) else {}
    missing: list[str] = []
    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for spec in _CATALOG_SPECS:
        asset_key, table_name, _ = spec
        rows_by_table[table_name] = _load_single_table(identity.root, assets, spec, missing)
    try:
        tables, locations_by_id = _extract_tables(rows_by_table)
    except (KeyError, TypeError) as error:
        logging.error("Frozen catalog row lacks required fields: %s", error)
        tables = {"apps": {}, "contents": {}, "goods": {}, "locations": {},
                  "travel_methods": {WALKING_TRAVEL_METHOD_ID: WALKING_TRAVEL_METHOD_NAME}}
        locations_by_id = {}
    reported_keys: set[str] = set()
    names = DisplayNames(
        apps=_FaultTolerantMapping("app", tables["apps"], reported_keys),
        contents=_FaultTolerantMapping("content", tables["contents"], reported_keys),
        goods=_FaultTolerantMapping("goods", tables["goods"], reported_keys),
        locations=_FaultTolerantMapping("location", tables["locations"], reported_keys),
        travel_methods=_FaultTolerantMapping("travel_method", tables["travel_methods"], reported_keys),
    )
    return ViewerCatalog(
        names=names,
        locations_by_id=locations_by_id,
        missing_assets=tuple(missing),
        reported_keys=reported_keys,
    )


def _prepare_purchase_orders(
    catalog: ViewerCatalog, snapshot: Mapping[str, Any], orders: Mapping[str, Mapping[str, Any]],
) -> dict[str, Mapping[str, Any]]:
    """@brief 为缺失订单记录补充占位渠道订单并单键记录英文错误日志。"""
    safe_orders = dict(orders)
    order_ids = snapshot.get("data", {}).get("order_ids") or []
    for order_id in order_ids:
        if order_id in safe_orders:
            continue
        dedup_key = f"order:{order_id}"
        if dedup_key not in catalog.reported_keys:
            catalog.reported_keys.add(dedup_key)
            logging.error("Purchase activity has no recorded order: %s", order_id)
        safe_orders[order_id] = {"order_id": order_id, "goods_id": order_id, "app_id": None}
    return safe_orders


def _prepare_assistant_snapshot(catalog: ViewerCatalog, snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """@brief 为缺失或空白提问的个人助手快照填充容错占位符并记录一次错误日志。"""
    data = dict(snapshot.get("data") or {})
    prompt = data.get("prompt")
    if isinstance(prompt, str) and prompt_summary(prompt):
        return dict(snapshot)
    if "prompt:prompt" not in catalog.reported_keys:
        catalog.reported_keys.add("prompt:prompt")
        logging.error("Missing recorded object name: %s %s", "prompt", "prompt")
    data["prompt"] = "名称缺失（prompt）"
    return {**snapshot, "data": data}


def render_activity_phrase(
    catalog: ViewerCatalog,
    snapshot: Mapping[str, Any],
    content_ids: Sequence[str | None],
    orders: Mapping[str, Mapping[str, Any]],
) -> str:
    """@brief 通过 display_wording.activity_phrase 生成容错活动显示写法。"""
    kind = snapshot.get("kind")
    if kind not in _SPECIAL_ACTIVITY_KINDS and kind not in ACTIVITY_KIND_LABELS:
        return "—"
    prepared_snapshot: Mapping[str, Any] = snapshot
    prepared_orders: Mapping[str, Mapping[str, Any]] = orders
    prepared_contents = content_ids
    if kind == "purchase":
        prepared_orders = _prepare_purchase_orders(catalog, snapshot, orders)
    elif kind == "assistant":
        prepared_snapshot = _prepare_assistant_snapshot(catalog, snapshot)
    elif kind == "interact" and (snapshot.get("data") or {}).get("app_id") is None and not content_ids:
        prepared_contents = [(snapshot.get("data") or {}).get("content_id")]
    try:
        return activity_phrase(catalog.names, prepared_snapshot, prepared_contents, prepared_orders)
    except Exception as error:
        logging.error("Activity phrase rendering failed: %s", error)
        return "—"


def render_phone_phrase(catalog: ViewerCatalog, data: Mapping[str, Any]) -> str:
    """@brief 通过 display_wording.phone_phrase 生成容错手机事件显示写法。"""
    kind = data.get("kind")
    if kind not in _KNOWN_PHONE_KINDS:
        return "—"
    if kind == "app_foreground" and data.get("step") not in _KNOWN_FOREGROUND_STEPS:
        app_name = render_app_name(catalog, data.get("app_id"))
        return f"app 前台 · {app_name} · {data.get('step')}"
    try:
        return phone_phrase(catalog.names, data)
    except Exception as error:
        logging.error("Phone phrase rendering failed: %s", error)
        return "—"


def render_location_name(catalog: ViewerCatalog, location_id: str | None) -> str:
    """@brief 查询地点显示名称（含分店全角括号），缺失时返回占位名。"""
    return str(display_name(catalog.names, "location", location_id))


def render_goods_name(catalog: ViewerCatalog, goods_id: str | None) -> str:
    """@brief 查询商品显示名称，缺失时返回占位名。"""
    return str(display_name(catalog.names, "goods", goods_id))


def render_app_name(catalog: ViewerCatalog, app_id: str | None) -> str:
    """@brief 查询应用显示名称，缺失时返回占位名。"""
    return str(display_name(catalog.names, "app", app_id))
