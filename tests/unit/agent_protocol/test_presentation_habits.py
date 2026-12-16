"""运行清单不再保留退役的 persona_habit_responses，升级为清单 v11 并冻结 content_filter 模型身份。"""

from worldmock.state.identity import RUN_MANIFEST_SCHEMA_VERSION


def test_compiled_habit_responses_are_retired_from_actual_run_manifest(engine_factory):
    """新创建的运行清单不含 persona_habit_responses，清单版本为 11 且冻结 content_filter 阶段指纹。"""
    engine = engine_factory()
    manifest = engine.context.store.manifest
    assert manifest["schema_version"] == RUN_MANIFEST_SCHEMA_VERSION == 11
    assert "persona_habit_responses" not in manifest
    assert "content_filter" in manifest["model_identity"]["prompt_sha256s"]
    assert "content_filter" in manifest["model_identity"]["tool_schema_sha256s"]
