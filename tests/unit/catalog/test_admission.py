"""当前目录清单的原始字节漂移必须在真实加载入口被拒绝。"""

import json

import pytest

from worldmock.resource_engine.registration.admission import validate_map
from worldmock.resource_engine.registration.errors import RegistrationError
from worldmock.resource_engine.catalog.identity import refresh_manifest_identity
from worldmock.resource_engine.catalog.loader import load_catalog, validate_catalog_files
from worldmock.foundation.serialization import canonical_json


@pytest.mark.parametrize("change", ["bytes", "digest", "size", "missing", "manifest_hash"])
def test_file_identity_drift_is_rejected(catalog_dir, change):
    manifest = json.loads((catalog_dir / "manifest.json").read_bytes())
    path = catalog_dir / manifest["files"][0]["path"]
    if change == "bytes":
        path.write_bytes(path.read_bytes() + b" ")
    elif change == "missing":
        path.unlink()
    else:
        if change == "digest":
            manifest["files"][0]["sha256"] = "0" * 64
        elif change == "size":
            manifest["files"][0]["size_bytes"] += 1
        else:
            manifest["catalog_content_sha256"] = "0" * 64
        (catalog_dir / "manifest.json").write_bytes(canonical_json(manifest) + b"\n")
    with pytest.raises(RegistrationError):
        load_catalog(catalog_dir, 7)


HOME_OFFICE = '{"a":"home","b":"office","length_m":12600}'
FIXTURE_MAP_SHA256 = "c4d0e3f83e4b7684c8bc2a113b4becf8260b3621729a8e9b1ff2d69362a4289a"


def declare(directory, *lines):
    """把声明的距离写进夹具副本并按生产发布入口登记这个可选文件。"""
    (directory / "map.jsonl").write_bytes(b"".join(line.encode() + b"\n" for line in lines))
    refresh_manifest_identity(directory)


def refusal(directory):
    """带种子的加载与不带种子的纯校验必须给出同一个登记失败。"""
    with pytest.raises(RegistrationError) as loaded:
        load_catalog(directory, 7)
    with pytest.raises(RegistrationError) as checked:
        validate_catalog_files(directory)
    assert str(loaded.value) == str(checked.value)
    return loaded.value


@pytest.mark.parametrize("lines,code,detail", [
    (['{"a":"home","b":"home","length_m":5}'], "ENVIRONMENT_KIND_INVALID",
     "map.jsonl:1 Map endpoints must satisfy a < b."),
    ([HOME_OFFICE, '{"a":"store","b":"park","length_m":5}'], "ENVIRONMENT_KIND_INVALID",
     "map.jsonl:2 Map endpoints must satisfy a < b."),
    ([HOME_OFFICE, '{"a":"cafe","b":"home","length_m":5}'], "ENVIRONMENT_KIND_INVALID",
     "map.jsonl:2 Map rows must be sorted by (a, b)."),
    ([HOME_OFFICE, '{"a":"home","b":"noodle-1","length_m":5}'], "ENVIRONMENT_KIND_INVALID",
     "map.jsonl:2 Map rows must be sorted by (a, b)."),
    ([HOME_OFFICE, '{"a":"home","b":"park","length_m":5}', '{"a":"home","b":"office","length_m":6}'],
     "ENVIRONMENT_ID_DUPLICATE", "map.jsonl:1 and map.jsonl:3 declare the same pair home-office."),
    ([HOME_OFFICE, HOME_OFFICE], "ENVIRONMENT_ID_DUPLICATE",
     "map.jsonl:1 and map.jsonl:2 declare the same pair home-office."),
    ([HOME_OFFICE, '{"a":"home","b":"school","length_m":5}'], "ENVIRONMENT_REF_UNKNOWN",
     "map.jsonl:2 Unknown location_id: school."),
    (['{"a":"gym","b":"home","length_m":5}'], "ENVIRONMENT_REF_UNKNOWN", "map.jsonl:1 Unknown location_id: gym."),
    (['{"a":"home","b":"公司","length_m":5}'], "ENVIRONMENT_REF_UNKNOWN", "map.jsonl:1 Unknown location_id: 公司."),
])
def test_declared_distance_rows_are_checked_against_registered_places_with_line_numbers(
        catalog_dir, lines, code, detail):
    declare(catalog_dir, *lines)
    failure = refusal(catalog_dir)
    assert (failure.code, failure.detail) == (code, detail)


@pytest.mark.parametrize("lines,code,detail", [
    (['{"a":"home","b":"school","length_m":5}', '{"a":"park","b":"home","length_m":5}'],
     "ENVIRONMENT_KIND_INVALID", "map.jsonl:2 Map endpoints must satisfy a < b."),
    ([HOME_OFFICE, HOME_OFFICE, '{"a":"home","b":"school","length_m":5}'],
     "ENVIRONMENT_REF_UNKNOWN", "map.jsonl:3 Unknown location_id: school."),
    (['{"a":"home","b":"park","length_m":5}', HOME_OFFICE, '{"a":"home","b":"park","length_m":5}'],
     "ENVIRONMENT_ID_DUPLICATE", "map.jsonl:1 and map.jsonl:3 declare the same pair home-park."),
    (['{"a":"office","b":"park","length_m":4000}', HOME_OFFICE, '{"a":"home","b":"park","length_m":3000}'],
     "ENVIRONMENT_KIND_INVALID", "map.jsonl:2 Map rows must be sorted by (a, b)."),
])
def test_declared_distance_checks_run_in_the_documented_order(catalog_dir, lines, code, detail):
    """端点次序先于端点登记，登记先于重复，重复先于行次序，行次序先于互相矛盾。"""
    declare(catalog_dir, *lines)
    failure = refusal(catalog_dir)
    assert (failure.code, failure.detail) == (code, detail)


def test_contradicting_declarations_are_refused_with_the_shorter_route(catalog_dir):
    declare(catalog_dir, HOME_OFFICE, '{"a":"home","b":"park","length_m":3000}',
            '{"a":"office","b":"park","length_m":4000}')
    failure = refusal(catalog_dir)
    assert str(failure) == (
        "MAP_DISTANCE_CONTRADICTED: A declared distance is longer than a route through other declared distances. "
        "map.jsonl:1 home-office declares 12600 m but home -> park -> office is 7000 m.")


@pytest.mark.parametrize("lines,detail", [
    (['{"a":"home","b":"noodle-1","length_m":100}', '{"a":"home","b":"office","length_m":5000}',
      '{"a":"noodle-1","b":"noodle-2","length_m":100}', '{"a":"noodle-2","b":"office","length_m":100}'],
     "map.jsonl:2 home-office declares 5000 m but home -> noodle-1 -> noodle-2 -> office is 300 m."),
    (['{"a":"home","b":"noodle-1","length_m":100}', '{"a":"home","b":"noodle-2","length_m":100}',
      '{"a":"home","b":"office","length_m":5000}', '{"a":"noodle-1","b":"office","length_m":100}',
      '{"a":"noodle-2","b":"office","length_m":100}'],
     "map.jsonl:3 home-office declares 5000 m but home -> noodle-1 -> office is 200 m."),
    (['{"a":"cafe","b":"home","length_m":9000}', '{"a":"cafe","b":"office","length_m":1000}',
      '{"a":"home","b":"office","length_m":1000}', '{"a":"home","b":"park","length_m":50}',
      '{"a":"home","b":"store","length_m":900}', '{"a":"park","b":"store","length_m":50}'],
     "map.jsonl:1 cafe-home declares 9000 m but cafe -> office -> home is 2000 m."),
])
def test_contradiction_reports_the_first_failing_row_and_the_smallest_shortest_route(catalog_dir, lines, detail):
    declare(catalog_dir, *lines)
    failure = refusal(catalog_dir)
    assert (failure.code, failure.detail) == ("MAP_DISTANCE_CONTRADICTED", detail)


@pytest.mark.parametrize("direct", [7000, 6999, 1000])
def test_direct_distance_not_longer_than_the_detour_is_accepted(catalog_dir, direct):
    """绕行总长等于声明值不算矛盾；把直达改到不超过绕行就能加载，三条声明值照样算数。"""
    declare(catalog_dir, f'{{"a":"home","b":"office","length_m":{direct}}}',
            '{"a":"home","b":"park","length_m":3000}', '{"a":"office","b":"park","length_m":4000}')
    validate_catalog_files(catalog_dir)
    catalog = load_catalog(catalog_dir, 7)
    assert (catalog.shortest_m("home", "office"), catalog.shortest_m("home", "park"),
            catalog.shortest_m("office", "park")) == (direct, 3000, 4000)
    validate_map(catalog.map_data, set(catalog.locations))


def test_shortening_one_declaration_too_far_contradicts_another_row(catalog_dir):
    """直达改得太短时，轮到另一条声明比经它绕行更长，报的是那一行。"""
    declare(catalog_dir, '{"a":"home","b":"office","length_m":999}',
            '{"a":"home","b":"park","length_m":3000}', '{"a":"office","b":"park","length_m":4000}')
    failure = refusal(catalog_dir)
    assert (failure.code, failure.detail) == (
        "MAP_DISTANCE_CONTRADICTED", "map.jsonl:3 office-park declares 4000 m but office -> home -> park is 3999 m.")


def test_declaration_file_without_rows_leaves_the_map_unchanged(catalog_dir):
    declare(catalog_dir)
    validate_catalog_files(catalog_dir)
    catalog = load_catalog(catalog_dir, 7)
    assert "map.jsonl" in [entry.path for entry in catalog.manifest.files]
    assert catalog.map_sha256 == FIXTURE_MAP_SHA256


def test_assistant_apps_admitted_without_bindings_and_sorted_in_catalog(tmp_path):
    """@brief role='assistant' 豁免静态内容与商户绑定，按 app_id 升序导出 assistant_app_ids 并保留可选记忆分类。"""
    import shutil
    from tests.data_paths import MULTI_AGENT_ENVIRONMENT_ROOT
    from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows

    multi_dir = MULTI_AGENT_ENVIRONMENT_ROOT / "catalog"
    try:
        validate_catalog_files(multi_dir)
        multi = load_catalog(multi_dir, 7)
    except Exception as exc:
        raise AssertionError(f"Assistant apps without static bindings must be admitted: {exc}") from exc
    assert multi.assistant_app_ids == ("chatgpt", "claude")
    assert multi.apps["chatgpt"].role == "assistant" and multi.apps["claude"].role == "assistant"
    assert "chatgpt" not in multi.apps_by_action["purchase"]
    assert all("chatgpt" not in bound for bound in multi.apps_by_travel_method.values())

    env_copy = copy_environment(tmp_path / "with-kimi")
    apps = catalog_rows(env_copy, "app-catalog.jsonl")
    apps.append({"app_id": "kimi", "memory_category": "生活", "name": "Kimi", "role": "assistant"})
    apps.sort(key=lambda row: row["app_id"])
    write_catalog_rows(env_copy, "app-catalog.jsonl", apps)
    cat_copy = env_copy / "catalog"
    validate_catalog_files(cat_copy)
    loaded = load_catalog(cat_copy, 7)
    assert loaded.assistant_app_ids == ("kimi",)
    assert loaded.apps["kimi"].memory_category == "生活"
    shutil.rmtree(env_copy)


@pytest.mark.parametrize("case,expected_code", [
    ("actions_nonempty", "APP_ROLE_BINDING_INVALID"),
    ("travel_methods_nonempty", "APP_ROLE_BINDING_INVALID"),
    ("actions_empty_explicit", "APP_ROLE_BINDING_INVALID"),
    ("travel_methods_empty_explicit", "APP_ROLE_BINDING_INVALID"),
    ("location_ref", "APP_ROLE_BINDING_INVALID"),
    ("goods_ref", "APP_ROLE_BINDING_INVALID"),
    ("content_ref", "APP_ROLE_BINDING_INVALID"),
    ("reminder_ref", "APP_ROLE_BINDING_INVALID"),
    ("footprint_pool_ref", "APP_ROLE_BINDING_INVALID"),
    ("collides_location", "APP_NAME_COLLIDES_LOCATION"),
    ("unsorted_id", "ENVIRONMENT_KIND_INVALID"),
    ("duplicate_name", "ENVIRONMENT_ID_DUPLICATE"),
])
def test_assistant_app_rejects_exclusive_bindings_and_external_references(tmp_path, case, expected_code):
    """@brief 个人助手应用携带动作/出行字段（含显式空数组）、被外部目录或回调引用、撞名或乱序均拒绝。"""
    from tests.life.environment_inputs import catalog_rows, copy_environment, write_catalog_rows

    root = copy_environment(tmp_path / case)
    apps = catalog_rows(root, "app-catalog.jsonl")
    assistant_row = {"app_id": "chatgpt", "name": "ChatGPT", "role": "assistant"}
    if case == "actions_nonempty":
        assistant_row["actions"] = ["purchase"]
    elif case == "travel_methods_nonempty":
        assistant_row["travel_method_ids"] = ["walking"]
    elif case == "actions_empty_explicit":
        assistant_row["actions"] = []
    elif case == "travel_methods_empty_explicit":
        assistant_row["travel_method_ids"] = []
    elif case == "collides_location":
        assistant_row["name"] = " 三杯咖啡 "
    elif case == "duplicate_name":
        assistant_row["name"] = " 美团 "

    if case == "unsorted_id":
        apps.append(assistant_row)
    else:
        apps = sorted([*apps, assistant_row], key=lambda row: row["app_id"])
    write_catalog_rows(root, "app-catalog.jsonl", apps)

    if case == "location_ref":
        locs = catalog_rows(root, "location.jsonl")
        next(row for row in locs if row["location_id"] == "home")["app_ids"] = ["chatgpt"]
        write_catalog_rows(root, "location.jsonl", locs)
    elif case == "goods_ref":
        goods = catalog_rows(root, "merchant-catalog.jsonl")
        next(row for row in goods if row["goods_id"] == "online-notebook")["app_ids"] = ["bilibili", "chatgpt"]
        write_catalog_rows(root, "merchant-catalog.jsonl", goods)
    elif case == "content_ref":
        contents = catalog_rows(root, "content-catalog.jsonl")
        next(row for row in contents if row["content_id"] == "c-article")["app_ids"] = ["bilibili", "chatgpt"]
        write_catalog_rows(root, "content-catalog.jsonl", contents)
    elif case == "reminder_ref":
        write_catalog_rows(root, "callbacks.jsonl", [
            {"state": "stock", "initial": 1, "cap": 3, "reset_on_goods": []},
            {"rule_id": "r1", "trigger": {"class": "time", "key": "run_start"},
             "effect": {"type": "state_delta", "state": "stock", "delta": -1},
             "notify": {"when": {"state": "stock", "below": 1}, "channel": "app_push",
                        "app_id": "chatgpt", "text": "提醒"}},
        ])
    elif case == "footprint_pool_ref":
        write_catalog_rows(root, "callbacks.jsonl", [
            {"rule_id": "r1", "trigger": {"class": "time", "key": "run_start"},
             "effect": {"type": "footprint_chain",
                        "steps": [{"kind": "browse", "app_pool": ["chatgpt"], "pick": "random"}]}},
        ])

    failure = refusal(root / "catalog")
    assert failure.code == expected_code
