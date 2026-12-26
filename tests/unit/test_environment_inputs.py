"""验证完整环境输入、原文字节身份与独立失败汇总。"""

from pathlib import Path
import shutil
import tomllib

import pytest
from pydantic import ValidationError

from tests.frozen_inputs import assert_deeply_immutable
from tests.life.persona_inputs import REQUIRED_PERSONA_FIELDS, declare, drop_field, edit_persona, set_field
from worldmock.configuration.inputs.environment import (
    EnvironmentInputError,
    load_environment,
    parse_persona_file,
    parse_personas_dir,
    parse_run_config_file,
)
from worldmock.configuration.inputs.models import (
    ModelMetadata,
    ModelProfileConfig,
    ModelRoutingConfig,
    ModelStageOverride,
    PersonaConfig,
    RunConfig,
    effective_max_tokens,
)
from worldmock.configuration.model.model_metadata import (
    load_active_metadata,
    parse_model_metadata,
    verify_active_credentials,
)
from worldmock.configuration.persona.role import (
    PERSONA_ROLE_HANZI_BUDGET,
    compile_persona_role,
    format_role_markdown,
    role_hanzi_count,
)
from worldmock.configuration.inputs.validation import validate_environment


SOURCE = Path(__file__).resolve().parents[1] / "fixtures/dataset-environment"


def metadata(config):
    return ModelMetadata(requested_model=config.requested_model, metadata_url=config.metadata_url,
                         context_window=524288, max_output_tokens=32768)


@pytest.fixture
def environment(tmp_path):
    target = tmp_path / "environment"
    shutil.copytree(SOURCE, target)
    return target


def test_full_inputs_are_loaded_without_writes(environment):
    before = {path.relative_to(environment): path.read_bytes() for path in environment.rglob("*") if path.is_file()}
    loaded = load_environment(environment, metadata_loader=metadata)
    assert len(loaded.personas) == 1
    assert loaded.personas[0].agent_id == 1
    assert loaded.persona_by_id[1] == loaded.personas[0]
    assert loaded.persona_paths[1] == "personas/persona_1.toml"
    assert loaded.home_location_ids[1] == "home"
    assert loaded.workplace_location_ids[1] == "office"
    assert set(loaded.model_metadata) == {"reasoner", "fast_search"}
    assert loaded.model_metadata["reasoner"].context_window == 524288
    assert loaded.model_metadata["fast_search"].context_window == 524288
    assert_deeply_immutable(loaded)
    after = {path.relative_to(environment): path.read_bytes() for path in environment.rglob("*") if path.is_file()}
    assert after == before


def test_persona_and_config_serialize_without_warnings_and_keep_arrays_as_written(environment):
    """警告升成错误后，序列化人设表与运行配置都不抛；数组在模型里冻结成元组，dump(mode='json') 时还原成 JSON 数组。"""
    import warnings

    loaded = load_environment(environment, metadata_loader=metadata)
    persona = loaded.personas[0]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        persona.model_dump(mode="json")
        loaded.config.model_dump(mode="json")
    assert [str(item.message) for item in caught] == []
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        dumped_persona = persona.model_dump(mode="json")
        loaded.config.model_dump(mode="json")
    assert type(persona.physiology.lunch_window) is tuple and type(persona.physiology.dinner_window) is tuple
    assert type(persona.sociology.relationships) is tuple
    assert type(persona.sociology.relationships[0].channels) is tuple
    assert type(persona.psychology.preferences.apps) is tuple
    assert type(persona.sociology.work_schedule.weekly["mon"].breaks) is tuple
    assert type(persona.sociology.work_schedule.weekly["mon"].breaks[0]) is tuple
    assert type(loaded.config.calendar.spring_festival_dates) is tuple
    written = tomllib.loads((environment / "personas" / "persona_1.toml").read_text(encoding="utf-8"))
    assert dumped_persona["physiology"]["lunch_window"] == written["physiology"]["lunch_window"]
    assert dumped_persona["physiology"]["dinner_window"] == written["physiology"]["dinner_window"]
    assert dumped_persona["psychology"]["preferences"] == written["psychology"]["preferences"]
    assert dumped_persona["sociology"]["relationships"] == written["sociology"]["relationships"]
    assert dumped_persona["sociology"]["work_schedule"]["weekly"] == written["sociology"]["work_schedule"]["weekly"]
    assert type(dumped_persona["sociology"]["relationships"]) is list
    assert type(dumped_persona["sociology"]["work_schedule"]["weekly"]["mon"]["breaks"][0]) is list


def test_valid_environment_result_has_only_public_identity(environment):
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": True, "environment_id": "artificial-test", "environment_version": "4",
    }


def test_independent_invalid_inputs_are_all_reported(environment):
    (environment / "personas" / "persona_1.toml").write_bytes(b"schema_version = 5\n")
    (environment / "config.toml").write_bytes(b"schema_version = 6\n")
    (environment / "catalog/app-catalog.jsonl").write_bytes(b"[]\n")
    result = validate_environment(environment, metadata_loader=metadata)
    assert result["valid"] is False
    assert {row["path"] for row in result["errors"]} == {"personas/persona_1.toml", "config.toml", "catalog"}
    assert {row["code"] for row in result["errors"]} >= {"PERSONA_INVALID", "RUN_CONFIG_INVALID"}
    assert all(set(row) == {"path", "code", "reason"} for row in result["errors"])


def test_persona_hash_uses_raw_file_not_story_only(environment):
    persona_path = environment / "personas" / "persona_1.toml"
    original, original_hash = parse_persona_file(persona_path)
    with persona_path.open("ab") as output:
        output.write(b"\n# Same persona facts, different source bytes.\n")
    changed, changed_hash = parse_persona_file(persona_path)
    assert original == changed
    assert original_hash != changed_hash


@pytest.mark.parametrize("filename,parse,code", [
    ("personas/persona_1.toml", parse_persona_file, "PERSONA_INVALID"),
    ("config.toml", parse_run_config_file, "RUN_CONFIG_INVALID"),
])
@pytest.mark.parametrize("prefix,ending", [(b"\xef\xbb\xbf", b"\n"), (b"", b"\r\n")])
def test_raw_input_encoding_is_strict(environment, filename, parse, code, prefix, ending):
    path = environment / filename
    path.write_bytes(prefix + path.read_bytes().replace(b"\n", ending))
    with pytest.raises(EnvironmentInputError) as caught:
        parse(path)
    assert caught.value.code == code


@pytest.mark.parametrize("dotted,value", [
    ("initial_state.relaxation_need", -0.1), ("initial_state.relaxation_need", 1.1),
    ("initial_state.social_need", float("inf")), ("initial_state.social_need", float("nan")),
    ("agent_id", True), ("initial_state.balance_fen", -1),
    ("physiology.chronotype_midsleep", 24.0), ("physiology.chronotype_midsleep", -0.1),
    ("physiology.sleep_need_hours", 6.9), ("physiology.sleep_need_hours", 9.1),
    ("physiology.sleep_need_hours", float("nan")),
    ("psychology.drives.social_need_growth_per_hour", 0.01),
    ("psychology.drives.social_need_growth_per_hour", 0.11),
    ("psychology.adaptations.coping", ""),
    ("background_story", "retired"), ("health_habits", "retired"),
    ("wake_window", ["07:00", "07:30"]), ("bedtime_window", ["23:00", "24:00"]),
    ("leave_home_window", ["08:00", "08:30"]), ("leave_work_window", ["18:00", "18:30"]),
    ("arrive_home_window", ["19:00", "19:30"]), ("tastes", {}), ("habits", []),
    ("identity", {"age": 30}), ("body", {"mass_kg": 65.0}), ("initial_location", "家"),
    ("initial_balance_fen", 100), ("initial_relaxation_need", 0.2), ("initial_social_need", 0.2),
    ("big_five", {"openness": 4}), ("world_dynamics", {"social_need_growth_per_hour": 0.06}),
])
def test_persona_invalid_or_retired_values_fail(dotted, value):
    payload = tomllib.loads((SOURCE / "personas" / "persona_1.toml").read_text(encoding="utf-8"))
    set_field(payload, dotted, value)
    with pytest.raises(ValidationError):
        PersonaConfig.model_validate(payload)


@pytest.mark.parametrize("field,value", [
    ("schema_version", 3), ("schema_version", 4), ("schema_version", 5),
    ("seed", True), ("seed", 7.0), ("candidate_pool_limit", 100),
    ("candidate_presentation_limit", 20), ("rotation_quota_ratio", 0.15), ("rotation_stale_seconds", 86400),
    ("max_same_moment_decisions", 6), ("idle_reconsideration_interval_seconds", 900),
    ("scenario_id", "old"),
])
def test_run_configuration_rejects_retired_or_coerced_values(field, value):
    payload = tomllib.loads((SOURCE / "config.toml").read_text(encoding="utf-8"))
    payload[field] = value
    with pytest.raises(ValidationError):
        RunConfig.model_validate(payload)


@pytest.mark.parametrize("field,low,high", [
    ("max_retries", 0, 10), ("transport_max_retries", 0, 10), ("max_react_turns", 1, 64),
    ("reflection_validation_max_retries", 0, 5), ("day_plan_validation_max_retries", 0, 5),
    ("content_filter_validation_max_retries", 0, 5),
])
def test_model_budgets_are_strict_bounded_integers(field, low, high):
    payload = tomllib.loads((SOURCE / "config.toml").read_text(encoding="utf-8"))["models"]["reasoner"]
    for value in (low, high):
        assert getattr(ModelProfileConfig.model_validate({**payload, field: value}), field) == value
    for value in (low - 1, high + 1, True, "1", 1.5):
        with pytest.raises(ValidationError):
            ModelProfileConfig.model_validate({**payload, field: value})


def test_model_profile_compact_trigger_and_prompt_cache_key(environment):
    """compact_trigger_tokens 默为 80000 且须处于 [16384, int(context_window * 0.85))；prompt_cache_key 仅收布尔。"""
    payload = tomllib.loads((SOURCE / "config.toml").read_text(encoding="utf-8"))["models"]["reasoner"]
    defaulted = ModelProfileConfig.model_validate(payload)
    assert defaulted.compact_trigger_tokens == 80000
    assert defaulted.prompt_cache_key is False

    limit = int(payload["context_window"] * 0.85)
    for valid_trigger in (16384, limit - 1):
        assert ModelProfileConfig.model_validate(
            {**payload, "compact_trigger_tokens": valid_trigger}
        ).compact_trigger_tokens == valid_trigger
    for bad_trigger in (16383, True, "80000", 80000.5):
        with pytest.raises(ValidationError):
            ModelProfileConfig.model_validate({**payload, "compact_trigger_tokens": bad_trigger})
    with pytest.raises(ValidationError, match="compact_trigger_tokens must be strictly less than"):
        ModelProfileConfig.model_validate({**payload, "compact_trigger_tokens": limit})

    assert ModelProfileConfig.model_validate({**payload, "prompt_cache_key": True}).prompt_cache_key is True
    for bad_flag in (1, 0, "true", None):
        with pytest.raises(ValidationError):
            ModelProfileConfig.model_validate({**payload, "prompt_cache_key": bad_flag})

    anchor = b"max_output_tokens = 16000\n"
    assert config_rejected(environment, anchor, anchor + f"compact_trigger_tokens = {limit}\n".encode()) == (
        "config.toml", "RUN_CONFIG_INVALID",
        "compact_trigger_tokens must be strictly less than int(context_window * 0.85)")
    assert config_rejected(environment, anchor, anchor + b'prompt_cache_key = "true"\n') == (
        "config.toml", "RUN_CONFIG_INVALID", "Run config validation failed")


@pytest.mark.parametrize("payload", [
    {}, {"data": []}, {"data": [{"id": "another", "context_window": 524288, "max_output_tokens": 32768}]},
    {"data": [{"id": "test-model", "context_window": True, "max_output_tokens": 32768}]},
    {"data": [{"id": "test-model", "context_window": 262143, "max_output_tokens": 32768}]},
    {"data": [{"id": "test-model", "context_window": 262144, "max_output_tokens": 262145}]},
])
def test_model_metadata_requires_actual_matching_capacity(payload):
    config, _ = parse_run_config_file(SOURCE / "config.toml")
    with pytest.raises(ValueError):
        parse_model_metadata(config.models["reasoner"], payload)


def test_duplicate_model_metadata_is_rejected():
    config, _ = parse_run_config_file(SOURCE / "config.toml")
    row = {"id": "test-model", "context_window": 524288, "max_output_tokens": 32768}
    with pytest.raises(ValueError):
        parse_model_metadata(config.models["reasoner"], {"data": [row, row]})


def test_model_metadata_supports_context_length_limit_context_and_optional_output():
    config, _ = parse_run_config_file(SOURCE / "config.toml")
    profile = config.models["reasoner"]

    moonshot_row = {"id": "test-model", "context_length": 1048576, "limit": {"context": 1048576}}
    parsed_moonshot = parse_model_metadata(profile, {"data": [moonshot_row]})
    assert parsed_moonshot.context_window == 1048576
    assert parsed_moonshot.max_output_tokens is None
    assert effective_max_tokens(profile.max_output_tokens, parsed_moonshot) == profile.max_output_tokens

    limit_only = parse_model_metadata(profile, {"data": [{"id": "test-model", "limit": {"context": 524288}}]})
    assert limit_only.context_window == 524288
    assert limit_only.max_output_tokens is None

    for bad_row in (
        {"id": "test-model", "context_window": 524288, "context_length": 262144},
        {"id": "test-model", "context_length": 524288, "limit": {"context": 262144}},
        {"id": "test-model", "context_window": 524288, "context_length": True},
        {"id": "test-model", "context_length": 524288, "limit": {"context": 0}},
        {"id": "test-model", "context_length": 524288, "limit": "invalid"},
        {"id": "test-model", "context_length": 524288, "max_output_tokens": 0},
        {"id": "test-model", "context_length": 524288, "max_output_tokens": True},
    ):
        with pytest.raises(ValueError, match="model context metadata is unavailable"):
            parse_model_metadata(profile, {"data": [bad_row]})

    oversized_profile = profile.model_copy(update={"max_output_tokens": 524289})
    with pytest.raises(ValueError, match="model context metadata is unavailable"):
        parse_model_metadata(oversized_profile, {"data": [{"id": "test-model", "context_length": 524288}]})


def test_initial_location_can_differ_from_home(environment):
    edit_persona(environment, lambda document: document["initial_state"].update(location="公司"))
    loaded = load_environment(environment, metadata_loader=metadata)
    assert loaded.home_location_ids[1] == "home"
    assert loaded.initial_location_ids[1] == "office"


def rejected(environment, mutate=None, **values):
    """人设表被真实人设文件解析拒绝时的（文件, 登记码, 英文原因）。"""
    path = edit_persona(environment, mutate) if mutate is not None else declare(environment, **values)
    with pytest.raises(EnvironmentInputError) as caught:
        parse_persona_file(path)
    return caught.value.path, caught.value.code, caught.value.reason


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6])
def test_old_schema_versions_are_rejected_without_an_old_format_reader(environment, version):
    """personas/*.toml 的结构版本是 7：写旧版（含 6）的文件直接被严格字面量拒绝，纯校验给出同一条 {path, code, reason}。"""
    reason = "schema_version: Input should be 7"
    assert rejected(environment, schema_version=version) == ("personas/persona_1.toml", "PERSONA_INVALID", reason)
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": False, "errors": [{"path": "personas/persona_1.toml", "code": "PERSONA_INVALID", "reason": reason}]}


def config_rejected(environment, original: bytes, replacement: bytes):
    """把夹具 config.toml 里恰好出现一次的一行换掉后，真实运行配置解析给出的（文件, 登记码, 英文原因）。"""
    path = environment / "config.toml"
    content = path.read_bytes()
    assert content.count(original) == 1
    path.write_bytes(content.replace(original, replacement))
    with pytest.raises(EnvironmentInputError) as caught:
        parse_run_config_file(path)
    return caught.value.path, caught.value.code, caught.value.reason


@pytest.mark.parametrize("written", [b"1", b"2", b"3", b"4", b"5", b"7", b"0", b'"6"', b"6.5", b"true"])
def test_config_schema_version_other_than_current_is_rejected_without_an_old_format_reader(environment, written):
    """config.toml 的结构版本是 6：写旧版本或非整数字面量的文件都被严格字面量拒绝，
    原因写出这个字段；纯校验给出同一条 {path, code, reason}。夹具写的 6 可以加载。"""
    assert parse_run_config_file(environment / "config.toml")[0].schema_version == 6
    reason = "schema_version: Input should be 6"
    assert config_rejected(environment, b"schema_version = 6\n", b"schema_version = " + written + b"\n") == (
        "config.toml", "RUN_CONFIG_INVALID", reason)
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": False, "errors": [{"path": "config.toml", "code": "RUN_CONFIG_INVALID", "reason": reason}]}


def test_config_without_a_schema_version_is_rejected_and_names_the_field(environment):
    """config.toml 的结构版本没有缺省值：整行不写时原因是这个字段必填。"""
    assert config_rejected(environment, b"schema_version = 6\n", b"") == (
        "config.toml", "RUN_CONFIG_INVALID", "schema_version is required")


def test_run_configuration_no_longer_has_a_persona_validation_budget(environment):
    """画像输出校验重试随模型抽取一起删除：config.toml 的模型档里再写这个键就是未知字段，文件被拒绝。"""
    payload = tomllib.loads((SOURCE / "config.toml").read_text(encoding="utf-8"))["models"]["reasoner"]
    assert "persona_validation_max_retries" not in ModelProfileConfig.model_fields
    with pytest.raises(ValidationError):
        ModelProfileConfig.model_validate({**payload, "persona_validation_max_retries": 2})
    anchor = b'requested_model = "test-model"\n'
    assert config_rejected(environment, anchor, anchor + b"persona_validation_max_retries = 3\n") == (
        "config.toml", "RUN_CONFIG_INVALID", "Run config validation failed")


@pytest.mark.parametrize("field", REQUIRED_PERSONA_FIELDS)
def test_each_required_persona_field_is_rejected_when_missing_and_named(environment, field):
    """人设表的必填字段没有缺省值：缺任何一个都以 PERSONA_INVALID 拒绝，原因写出这个字段的点分路径。"""
    assert rejected(environment, lambda document: drop_field(document, field)) == (
        "personas/persona_1.toml", "PERSONA_INVALID", f"{field} is required")


@pytest.mark.parametrize(("field", "value"), [
    (field, value) for field in ("repeat_fatigue", "familiar_attachment", "impulse_sensitivity")
    for value in ("mid", "None", "HIGH", "", 2, True)
])
def test_taste_levels_outside_the_four_are_rejected_with_the_field_named(environment, field, value):
    """口味与冲动敏感度档位只收四档 none、low、medium、high：别的词、大小写不同、空串、数字与布尔都以 PERSONA_INVALID
    拒绝，原因写出这个字段与四个合法值；纯校验给出同一条 {path, code, reason}。"""
    reason = f"psychology.drives.{field}: Input should be 'none', 'low', 'medium' or 'high'"
    assert rejected(environment, lambda document: document["psychology"]["drives"].update({field: value})) == (
        "personas/persona_1.toml", "PERSONA_INVALID", reason)
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": False, "errors": [{"path": "personas/persona_1.toml", "code": "PERSONA_INVALID", "reason": reason}]}


@pytest.mark.parametrize("level", ["none", "low", "medium", "high"])
@pytest.mark.parametrize("field", ["repeat_fatigue", "familiar_attachment", "impulse_sensitivity"])
def test_each_taste_level_loads_and_is_kept_as_written(environment, field, level):
    """四档的每一档都能加载，人设表里保留原档位名，Role 里映射为对应中文定性句。"""
    path = edit_persona(environment, lambda document: document["psychology"]["drives"].update({field: level}))
    loaded = parse_persona_file(path)[0]
    assert getattr(loaded.psychology.drives, field) == level
    role = compile_persona_role(loaded)
    if field == "impulse_sensitivity":
        assert role["psychology"]["impulse_style"]
    else:
        assert role["psychology"]["palate_style"][field]


@pytest.mark.parametrize("dotted", [
    "physiology.constitution", "sociology.mobility", "sociology.work_schedule", "initial_state.current_goals",
])
def test_optional_fields_may_be_left_out(environment, dotted):
    """v6 可选字段（体质、出行习惯、工作安排、当前阶段目标）缺省可加载且值为 None。"""
    loaded = parse_persona_file(edit_persona(environment, lambda doc: set_field(doc, dotted, None)))[0]
    node = loaded
    for part in dotted.split("."):
        node = getattr(node, part)
    assert node is None


@pytest.mark.parametrize("dotted", [
    "nickname", "physiology.height_cm", "psychology.drives.extra", "psychology.traits.extra",
    "psychology.adaptations.extra", "psychology.preferences.music",
    "sociology.extra", "sociology.relationships.0.birthday", "initial_state.extra",
])
def test_unknown_persona_keys_are_rejected_at_every_level(environment, dotted):
    """人设表是严格的：顶层、每张子表和数组的每一项里出现未知键都被拒绝，原因写出这个键。"""
    assert rejected(environment, lambda doc: set_field(doc, dotted, "extra")) == (
        "personas/persona_1.toml", "PERSONA_INVALID", f"{dotted} is not a persona field")


WINDOW_REASON = "must be two HH:MM clock times with start < end"


@pytest.mark.parametrize("field", ["lunch_window", "dinner_window"])
@pytest.mark.parametrize("window", [
    ("12:00",), ("12:00", "13:00", "14:00"), ("13:00", "13:00"), ("13:00", "12:00"),
    ("25:00", "26:00"), ("12:60", "13:00"),
])
def test_every_window_needs_two_clock_times_with_start_before_end(environment, field, window):
    """餐时窗口仅接受两个 HH:MM 钟点且起点严格早于终点；不成立时原因写出字段和这一条。"""
    assert rejected(environment, lambda doc: set_field(doc, f"physiology.{field}", list(window))) == (
        "personas/persona_1.toml", "PERSONA_INVALID", f"physiology.{field}: {WINDOW_REASON}")


@pytest.mark.parametrize("mutate,reason", [
    (lambda doc: doc["physiology"].update(age="32"), "physiology.age: Input should be a valid integer"),
    (lambda doc: doc["physiology"].update(age=32.0), "physiology.age: Input should be a valid integer"),
    (lambda doc: doc["sociology"]["relationships"][0].update(closeness="unknown"),
     "sociology.relationships.0.closeness: Input should be 'strong', 'moderate' or 'weak'"),
    (lambda doc: doc["sociology"]["relationships"][1].update(channels=["微信", " "]),
     "sociology.relationships.1.channels.1: String should match pattern '\\S'"),
    (lambda doc: doc["sociology"]["relationships"][1].update(channels=[""]),
     "sociology.relationships.1.channels.0: String should match pattern '\\S'"),
    (lambda doc: doc["sociology"]["relationships"][1].update(channels=["微信", 3]),
     "sociology.relationships.1.channels.1: Input should be a valid string"),
    (lambda doc: doc["sociology"]["relationships"][0].update(channels=[]),
     "sociology.relationships.0.channels: Tuple should have at least 1 item after validation, not 0"),
    (lambda doc: doc["sociology"]["relationships"][0].update(channels=["电话", "微信", "见面", "电话"]),
     "sociology.relationships.0.channels: Tuple should have at most 3 items after validation, not 4"),
    (lambda doc: doc["psychology"]["preferences"].update(apps=["哔哩哔哩", " "]),
     "psychology.preferences.apps.1: String should match pattern '\\S'"),
    (lambda doc: doc["psychology"]["preferences"].update(apps=[f"应用{index}" for index in range(33)]),
     "psychology.preferences.apps: Tuple should have at most 32 items after validation, not 33"),
    (lambda doc: doc["psychology"]["preferences"].update(content=[f"题材{index}" for index in range(33)]),
     "psychology.preferences.content: Tuple should have at most 32 items after validation, not 33"),
    (lambda doc: doc["psychology"]["preferences"].update(food=[f"菜{index}" for index in range(33)]),
     "psychology.preferences.food: Tuple should have at most 32 items after validation, not 33"),
    (lambda doc: doc["physiology"].update(sleep_need_hours=6.5),
     "physiology.sleep_need_hours: Input should be greater than or equal to 7"),
    (lambda doc: doc["psychology"]["drives"].update(social_need_growth_per_hour=0.2),
     "psychology.drives.social_need_growth_per_hour: Input should be less than or equal to 0.1"),
])
def test_table_format_and_formula_ranges_are_rejected_with_the_field_named(environment, mutate, reason):
    """保留的检查只有表的格式与计算要用的范围：类型、数值范围、条数上限；联系渠道只要求是一到三项非空白文字。"""
    assert rejected(environment, mutate) == ("personas/persona_1.toml", "PERSONA_INVALID", reason)


@pytest.mark.parametrize("age", [15, 16, 100, 101, 0, 130])
def test_age_takes_any_integer_the_dataset_writes(environment, age):
    """年龄不进任何计算，只要求是整数：16 以下、100 以上的写法都通过完整环境加载和纯校验。"""
    edit_persona(environment, lambda document: document["physiology"].update(age=age))
    assert validate_environment(environment, metadata_loader=metadata)["valid"] is True
    loaded = load_environment(environment, metadata_loader=metadata).personas[0]
    assert loaded.physiology.age == age
    role = compile_persona_role(loaded)
    assert role["physiology"]["age"] == age and f"{age}岁" in "\n".join(format_role_markdown(role))


@pytest.mark.parametrize("first,second", [
    (["飞书", "邮件", "飞书"], ["写信"]),
    (["短信"], ["Slack", "Zoom 视频", "当面聊"]),
    (["电话", "微信", "见面"], ["电话"]),
])
def test_relationship_channels_take_any_words_the_dataset_writes(environment, first, second):
    """联系渠道不设闭集：数据集写的任何非空白文字都通过完整环境加载和纯校验，一到三项，重复的词也不去重。"""
    def mutate(document):
        document["sociology"]["relationships"][0]["channels"] = first
        document["sociology"]["relationships"][1]["channels"] = second

    edit_persona(environment, mutate)
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": True, "environment_id": "artificial-test", "environment_version": "4"}
    loaded = load_environment(environment, metadata_loader=metadata).personas[0]
    assert [list(item.channels) for item in loaded.sociology.relationships] == [first, second]
    role = compile_persona_role(loaded)
    assert [item["channels"] for item in role["sociology"]["relationships"]] == [first, second]


def test_relationship_and_prior_facts_counts_are_capped(environment):
    """关系至多 8 条、偏好各至多 32 条、既往事实至多 32 条且各条总长不超过 2400 字符，正好到上限和空数组都可以加载。"""
    def rel_rows(count):
        def mutate(document):
            document["sociology"]["relationships"] = [
                {"person": f"朋友{index}", "role": "朋友", "closeness": "moderate", "channels": ["微信"]}
                for index in range(count)
            ]
        return mutate

    assert len(parse_persona_file(edit_persona(environment, rel_rows(8)))[0].sociology.relationships) == 8
    assert rejected(environment, rel_rows(9))[2] == (
        "sociology.relationships: Tuple should have at most 8 items after validation, not 9")
    assert parse_persona_file(edit_persona(environment, rel_rows(0)))[0].sociology.relationships == ()

    def pref_rows(count):
        return lambda doc: doc["psychology"]["preferences"].update(
            apps=[f"应用{i}" for i in range(count)],
            content=[f"题材{i}" for i in range(count)],
            food=[f"菜{i}" for i in range(count)],
        )

    loaded_prefs = parse_persona_file(edit_persona(environment, pref_rows(32)))[0].psychology.preferences
    assert (len(loaded_prefs.apps), len(loaded_prefs.content), len(loaded_prefs.food)) == (32, 32, 32)

    def fact_rows(count):
        return lambda doc: doc["initial_state"].update(prior_facts=[f"曾发生事件{i}" for i in range(count)])

    assert len(parse_persona_file(edit_persona(environment, fact_rows(32)))[0].initial_state.prior_facts) == 32
    assert rejected(environment, fact_rows(33))[2] == (
        "initial_state.prior_facts: Tuple should have at most 32 items after validation, not 33")

    exact_mixed = ["事实2026-01-05-" + "a" * 87 for _ in range(24)]
    assert sum(len(item) for item in exact_mixed) == 2400
    assert len(parse_persona_file(edit_persona(
        environment, lambda doc: doc["initial_state"].update(prior_facts=exact_mixed),
    ))[0].initial_state.prior_facts) == 24
    assert validate_environment(environment, metadata_loader=metadata)["valid"] is True

    over_mixed = [*exact_mixed[:-1], exact_mixed[-1] + "x"]
    over_reason = "initial_state.prior_facts: prior_facts total length exceeds 2400 characters: 2401 > 2400"
    assert rejected(
        environment, lambda doc: doc["initial_state"].update(prior_facts=over_mixed),
    ) == ("personas/persona_1.toml", "PERSONA_INVALID", over_reason)
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": False, "errors": [{"path": "personas/persona_1.toml", "code": "PERSONA_INVALID", "reason": over_reason}]}

    assert len(parse_persona_file(edit_persona(
        environment, lambda doc: doc["initial_state"].update(prior_facts=["a" * 2400]),
    ))[0].initial_state.prior_facts) == 1
    assert rejected(
        environment, lambda doc: doc["initial_state"].update(prior_facts=["a" * 2401]),
    ) == ("personas/persona_1.toml", "PERSONA_INVALID", over_reason)


def test_role_over_4000_hanzi_is_rejected_at_load(environment):
    """统一静态 Role 的总预算为 4000 汉字：正好 4000 汉字可以加载，4001 汉字在加载和纯校验时以 PERSONA_INVALID 拒绝。"""
    base = parse_persona_file(environment / "personas" / "persona_1.toml")[0]
    spare = PERSONA_ROLE_HANZI_BUDGET - role_hanzi_count(compile_persona_role(base))
    assert spare > 0
    exact = parse_persona_file(edit_persona(
        environment, lambda doc: doc["psychology"]["adaptations"].update(values=base.psychology.adaptations.values + "字" * spare),
    ))[0]
    assert role_hanzi_count(compile_persona_role(exact)) == PERSONA_ROLE_HANZI_BUDGET
    reason = f"persona role render exceeds budget: {PERSONA_ROLE_HANZI_BUDGET + 1} hanzi > {PERSONA_ROLE_HANZI_BUDGET} (input-side problem, not truncated)"
    assert rejected(
        environment, lambda doc: doc["psychology"]["adaptations"].update(values=base.psychology.adaptations.values + "字" * (spare + 1)),
    ) == ("personas/persona_1.toml", "PERSONA_INVALID", reason)
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": False, "errors": [{"path": "personas/persona_1.toml", "code": "PERSONA_INVALID", "reason": reason}]}


def test_preference_duplicates_are_kept_as_written(environment):
    """偏好里重复的词不替作者去重，Role 里照写的样子保留。"""
    def mutate(document):
        document["psychology"]["preferences"]["content"] = ["悬疑", "悬疑", "纪录片"]

    loaded = parse_persona_file(edit_persona(environment, mutate))[0]
    assert compile_persona_role(loaded)["psychology"]["preferences"]["content"] == ["悬疑", "悬疑", "纪录片"]


@pytest.mark.parametrize("original,replacement,reason", [
    ("energy_kcal = 1800.0", "energy_kcal = 2400.5", "initial energy exceeds maximum energy"),
    ("relaxation_need = 0.2", "relaxation_need = 1.5",
     "initial_state.relaxation_need: Input should be less than or equal to 1"),
    ('breaks = [["12:00", "13:00"]]', 'breaks = [["07:00", "08:00"]]',
     "sociology.work_schedule.weekly.mon: work shift breaks must lie within the shift"),
    ("mass_kg = 65.0", "mass_kg = 300.5", "physiology.mass_kg: Input should be less than or equal to 300"),
])
def test_other_persona_failures_name_the_field(environment, original, replacement, reason):
    """初始能量超上限沿用规定原因；其余字段取值与班次内部错误的原因先写出错的字段。"""
    path = environment / "personas" / "persona_1.toml"
    text = path.read_text(encoding="utf-8")
    assert original in text
    path.write_bytes(text.replace(original, replacement, 1).encode("utf-8"))
    with pytest.raises(EnvironmentInputError) as caught:
        parse_persona_file(path)
    assert (caught.value.code, caught.value.reason) == ("PERSONA_INVALID", reason)


def _add_second_persona(environment, agent_id: int = 2, name: str = "陈默") -> Path:
    src = (environment / "personas" / "persona_1.toml").read_text(encoding="utf-8")
    dst_text = (
        src.replace("agent_id = 1\n", f"agent_id = {agent_id}\n", 1)
        .replace('name = "林舟"\n', f'name = "{name}"\n', 1)
    )
    target = environment / "personas" / "persona_2.toml"
    target.write_bytes(dst_text.encode("utf-8"))
    return target


def test_multi_persona_dir_loads_sorted_and_checks_uniqueness(environment):
    """多个人设文件按 agent_id 升序返回；agent_id 或去空白姓名重复均在对应文件上拒绝。"""
    _add_second_persona(environment, agent_id=2, name="陈默")
    loaded = load_environment(environment, metadata_loader=metadata)
    assert [p.agent_id for p in loaded.personas] == [1, 2]
    assert loaded.persona_paths[2] == "personas/persona_2.toml"
    assert set(loaded.home_location_ids) == {1, 2}
    assert_deeply_immutable(loaded)

    _add_second_persona(environment, agent_id=1, name="陈默")
    with pytest.raises(EnvironmentInputError) as dup_id:
        parse_personas_dir(environment / "personas")
    assert (dup_id.value.path, dup_id.value.code, dup_id.value.reason) == (
        "personas/persona_2.toml", "PERSONA_INVALID", "duplicate agent_id: 1")

    _add_second_persona(environment, agent_id=2, name=" 林舟 ")
    with pytest.raises(EnvironmentInputError) as dup_name:
        parse_personas_dir(environment / "personas")
    assert (dup_name.value.path, dup_name.value.code, dup_name.value.reason) == (
        "personas/persona_2.toml", "PERSONA_INVALID", "duplicate persona name: 林舟")


def test_empty_or_missing_personas_dir_is_rejected(environment):
    """personas 目录缺失或没有任何合法 .toml 文件时以 PERSONA_INVALID 拒绝。"""
    (environment / "personas" / "persona_1.toml").unlink()
    with pytest.raises(EnvironmentInputError) as empty_err:
        parse_personas_dir(environment / "personas")
    assert empty_err.value.code == "PERSONA_INVALID"
    (environment / "personas").rmdir()
    with pytest.raises(EnvironmentInputError) as missing_err:
        parse_personas_dir(environment / "personas")
    assert missing_err.value.code == "PERSONA_INVALID"


def test_agent_overrides_and_routing_references_are_validated(environment):
    """路由引用未知档位被严格拦截，未匹配模型标识的元数据返回也会在加载阶段拒绝。"""
    assert config_rejected(environment, b'search = "fast_search"\n', b'search = "missing_profile"\n') == (
        "config.toml", "RUN_CONFIG_INVALID", "Run config validation failed")
    with pytest.raises(EnvironmentInputError) as bad_meta:
        load_environment(
            environment,
            metadata_loader=lambda cfg: ModelMetadata(
                requested_model="wrong-model", metadata_url=cfg.metadata_url,
                context_window=524288, max_output_tokens=32768))
    assert (bad_meta.value.path, bad_meta.value.code) == ("config.toml", "RUN_CONFIG_INVALID")


def test_config_context_window_and_agent_overrides_errors(environment, monkeypatch):
    """profile context_window 过小与未知 agent_overrides 分别在解析与加载阶段拒绝；未引用档位不请求元数据。"""
    cfg_path = environment / "config.toml"
    base = cfg_path.read_text(encoding="utf-8")
    low_ctx = base.replace("context_window = 262144\n", "context_window = 131072\n", 1)
    cfg_path.write_bytes(low_ctx.encode("utf-8"))
    with pytest.raises(EnvironmentInputError) as caught_ctx:
        parse_run_config_file(cfg_path)
    assert (caught_ctx.value.code, caught_ctx.value.reason) == (
        "RUN_CONFIG_INVALID", "context_window must be at least 262144 tokens")

    extra = base + (
        '\n[models.unused_backup]\nprovider = "openai_compatible"\n'
        'base_url = "https://unused.example.invalid/v1"\nrequested_model = "unused"\n'
        'api_key_env = "WORLDMOCK_UNUSED_KEY"\nmetadata_url = "https://unused.example.invalid/v1/models"\n'
        'context_window = 262144\nthinking = false\nmax_output_tokens = 2048\n'
        '\n[model_routing.agent_overrides."99"]\naction = "reasoner"\n'
    )
    cfg_path.write_bytes(extra.encode("utf-8"))
    assert validate_environment(environment, metadata_loader=metadata)["valid"] is False
    with pytest.raises(EnvironmentInputError) as caught_ovr:
        load_environment(environment, metadata_loader=metadata)
    assert caught_ovr.value.reason == "agent_overrides references unknown agent_id: 99"

    valid_extra = extra.replace('[model_routing.agent_overrides."99"]', '[model_routing.agent_overrides."1"]')
    cfg_path.write_bytes(valid_extra.encode("utf-8"))
    cfg, _ = parse_run_config_file(cfg_path)
    requested: list[str] = []

    def tracking_loader(profile):
        requested.append(profile.requested_model)
        return metadata(profile)

    monkeypatch.setenv("WORLDMOCK_TEST_API_KEY", "secret-token")
    monkeypatch.delenv("WORLDMOCK_UNUSED_KEY", raising=False)
    assert set(verify_active_credentials(cfg)) == {"reasoner", "fast_search"}
    loaded_meta = load_active_metadata(cfg, metadata_loader=tracking_loader)
    assert set(loaded_meta) == {"reasoner", "fast_search"}
    assert set(requested) == {"test-model", "test-search-model"}


def test_model_routing_and_profile_map_validation(environment):
    """人物覆盖不得全空、覆盖键须为规范正整数字符串，且 models 字典不得为空或含空白档名。"""
    with pytest.raises(ValidationError):
        ModelStageOverride()
    with pytest.raises(ValidationError):
        ModelRoutingConfig(action="r", search="r", plan_day="r", digest="r", content_filter="r",
                           agent_overrides={"01": ModelStageOverride(action="r")})
    raw = tomllib.loads((environment / "config.toml").read_text(encoding="utf-8"))
    with pytest.raises(ValidationError):
        RunConfig.model_validate({**raw, "models": {}})
    first_profile = raw["models"][next(iter(raw["models"]))]
    with pytest.raises(ValidationError):
        RunConfig.model_validate({**raw, "models": {" ": first_profile}})


@pytest.mark.parametrize("snippet", [
    'assistant = "reasoner"\n',
    '\n[model_routing.assistant_apps]\nchatgpt = "reasoner"\n',
    '\n[model_routing.agent_overrides."1"]\nassistant = "reasoner"\n',
])
def test_hidden_mode_rejects_any_assistant_routing_declaration(environment, snippet):
    """@brief 目录无个人助手应用时，config.toml 声明任何个人助手路由或覆盖均以 RUN_CONFIG_INVALID 拒绝。"""
    from worldmock.configuration.inputs.models import has_assistant_routing

    clean_cfg, _ = parse_run_config_file(environment / "config.toml")
    assert has_assistant_routing(clean_cfg.model_routing) is False
    cfg_path = environment / "config.toml"
    text = cfg_path.read_text(encoding="utf-8")
    if snippet.startswith("assistant ="):
        updated = text.replace('search = "fast_search"\n', 'search = "fast_search"\n' + snippet, 1)
    else:
        updated = text + snippet
    cfg_path.write_bytes(updated.encode("utf-8"))
    expected_reason = "model_routing must omit assistant settings when catalog has no assistant apps"
    with pytest.raises(EnvironmentInputError) as caught:
        load_environment(environment, metadata_loader=metadata)
    assert (caught.value.path, caught.value.code, caught.value.reason) == (
        "config.toml", "RUN_CONFIG_INVALID", expected_reason)
    assert validate_environment(environment, metadata_loader=metadata) == {
        "valid": False,
        "errors": [{"path": "config.toml", "code": "RUN_CONFIG_INVALID", "reason": expected_reason}],
    }


def test_enabled_mode_loads_multi_agent_fixture_and_resolves_three_tier_priority(tmp_path, monkeypatch):
    """@brief 启用模式下加载多智能体夹具并按 人物覆盖 > 应用专属路由 > 全局默认助手 三级优先级解析档位。"""
    from worldmock.configuration.inputs.models import (
        has_assistant_routing,
        referenced_profile_ids,
        resolve_assistant_profile_id,
    )

    multi_src = SOURCE.parent / "multi-agent-environment"
    target = tmp_path / "multi"
    shutil.copytree(multi_src, target)
    assert validate_environment(target, metadata_loader=metadata) == {
        "valid": True, "environment_id": "artificial-test", "environment_version": "4",
    }
    loaded = load_environment(target, metadata_loader=metadata)
    assert loaded.catalog.assistant_app_ids == ("chatgpt", "claude")
    assert set(loaded.model_metadata) == {"reasoner", "fast_search", "gpt_assistant", "claude_assistant"}
    routing = loaded.config.model_routing
    assert has_assistant_routing(routing) is True
    assert resolve_assistant_profile_id(routing, "chatgpt", 1) == "gpt_assistant"
    assert resolve_assistant_profile_id(routing, "claude", 1) == "claude_assistant"
    assert_deeply_immutable(loaded)

    sole_override = ModelStageOverride(assistant="reasoner")
    layered = ModelRoutingConfig(
        action="fast_search", search="fast_search", assistant="claude_assistant",
        assistant_apps={"chatgpt": "gpt_assistant"},
        plan_day="fast_search", digest="fast_search", content_filter="fast_search",
        agent_overrides={"2": sole_override},
    )
    assert resolve_assistant_profile_id(layered, "chatgpt", 2) == "reasoner"
    assert resolve_assistant_profile_id(layered, "claude", 2) == "reasoner"
    assert resolve_assistant_profile_id(layered, "chatgpt", 1) == "gpt_assistant"
    assert resolve_assistant_profile_id(layered, "claude", 1) == "claude_assistant"
    assert referenced_profile_ids(layered) == (
        "fast_search", "claude_assistant", "gpt_assistant", "reasoner",
    )

    monkeypatch.setenv("WORLDMOCK_TEST_API_KEY", "secret-token")
    assert set(verify_active_credentials(loaded.config)) == {
        "reasoner", "fast_search", "gpt_assistant", "claude_assistant",
    }


@pytest.mark.parametrize("case,expected_reason", [
    ("unknown_app", "model_routing.assistant_apps references unknown assistant app_id: kimi"),
    ("content_app", "model_routing.assistant_apps references unknown assistant app_id: bilibili"),
    ("missing_agent_binding", "model_routing cannot resolve assistant profile for app 'claude' and agent 1"),
    ("unknown_default_profile", "Run config validation failed"),
    ("unknown_app_profile", "Run config validation failed"),
    ("unknown_override_profile", "Run config validation failed"),
])
def test_enabled_mode_rejects_unknown_assistant_app_or_unroutable_agent_binding(tmp_path, case, expected_reason):
    """@brief 启用模式下未知助手 app_id、非助手 app、缺漏模型档绑定及未登记模型档名均以 RUN_CONFIG_INVALID 拒绝。"""
    multi_src = SOURCE.parent / "multi-agent-environment"
    target = tmp_path / case
    shutil.copytree(multi_src, target)
    cfg_path = target / "config.toml"
    text = cfg_path.read_text(encoding="utf-8")
    if case == "unknown_app":
        text = text.replace('claude = "claude_assistant"\n', 'claude = "claude_assistant"\nkimi = "claude_assistant"\n')
    elif case == "content_app":
        text = text.replace('claude = "claude_assistant"\n', 'claude = "claude_assistant"\nbilibili = "claude_assistant"\n')
    elif case == "missing_agent_binding":
        text = text.replace('assistant = "claude_assistant"\n', "").replace('claude = "claude_assistant"\n', "")
    elif case == "unknown_default_profile":
        text = text.replace('assistant = "claude_assistant"\n', 'assistant = "ghost_profile"\n')
    elif case == "unknown_app_profile":
        text = text.replace('chatgpt = "gpt_assistant"\n', 'chatgpt = "ghost_profile"\n')
    elif case == "unknown_override_profile":
        text = text + 'assistant = "ghost_profile"\n'
    cfg_path.write_bytes(text.encode("utf-8"))

    with pytest.raises(EnvironmentInputError) as caught:
        load_environment(target, metadata_loader=metadata)
    assert (caught.value.path, caught.value.code, caught.value.reason) == (
        "config.toml", "RUN_CONFIG_INVALID", expected_reason)
    result = validate_environment(target, metadata_loader=metadata)
    assert result["valid"] is False
    assert {"path": "config.toml", "code": "RUN_CONFIG_INVALID", "reason": expected_reason} in result["errors"]


def test_validate_environment_reports_unroutable_assistant_app_even_when_personas_fail(tmp_path):
    """@brief 人设文件校验失败导致人物列表为空时，validate_environment 仍汇总未绑定个人助手应用的路由错误。"""
    multi_src = SOURCE.parent / "multi-agent-environment"
    target = tmp_path / "broken-personas"
    shutil.copytree(multi_src, target)
    for p in (target / "personas").glob("*.toml"):
        p.write_bytes(b"schema_version = 1\n")
    cfg_path = target / "config.toml"
    text = (
        cfg_path.read_text(encoding="utf-8")
        .replace('assistant = "claude_assistant"\n', "")
        .replace('claude = "claude_assistant"\n', "")
    )
    cfg_path.write_bytes(text.encode("utf-8"))
    result = validate_environment(target, metadata_loader=metadata)
    assert result["valid"] is False
    assert {
        "path": "config.toml",
        "code": "RUN_CONFIG_INVALID",
        "reason": "model_routing cannot resolve assistant profile for app 'claude'",
    } in result["errors"]
