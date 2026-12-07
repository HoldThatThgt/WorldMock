"""@brief 完整多人物环境纯校验。"""

from __future__ import annotations

import logging
from pathlib import Path

from worldmock.foundation.errors import EnvironmentInputError
from worldmock.resource_engine.registration.errors import RegistrationError


def validate_environment(environment_root: Path, *, metadata_loader=None) -> dict:
    """@brief 各输入独立校验并汇总错误，不调用生成模型，不创建运行资产。"""
    from worldmock.configuration.inputs.environment import (
        _validate_agent_overrides,
        parse_personas_dir,
        parse_run_config_file,
        validate_assistant_routing,
        validate_weather_window,
    )
    from worldmock.resource_engine.catalog.loader import load_catalog, validate_catalog_files
    from worldmock.resource_engine.registration.admission import validate_environment_entries

    root, errors = Path(environment_root).absolute(), []
    _checked("catalog", lambda: validate_environment_entries(root), errors)
    personas_loaded = _checked("personas", lambda: parse_personas_dir(root / "personas"), errors)
    config = _checked("config.toml", lambda: parse_run_config_file(root / "config.toml"), errors)
    catalog_valid = _checked("catalog", lambda: (validate_catalog_files(root / "catalog"), True)[1], errors)
    catalog = None
    if config is not None:
        if personas_loaded is not None:
            personas = tuple(item.persona for item in personas_loaded)
            _checked("config.toml", lambda: _validate_agent_overrides(config[0], personas), errors)
        _checked("config.toml", lambda: _check_metadata(config[0], metadata_loader), errors)
        if catalog_valid:
            catalog = _checked("catalog", lambda: load_catalog(root / "catalog", config[0].seed), errors)
        if catalog is not None:
            checked_personas = tuple(item.persona for item in personas_loaded) if personas_loaded is not None else ()
            _checked("config.toml", lambda: validate_assistant_routing(config[0], checked_personas, catalog), errors)
            _checked("catalog", lambda: validate_weather_window(config[0], catalog), errors)
    if personas_loaded is not None and catalog is not None:
        personas = tuple(item.persona for item in personas_loaded)
        _checked("personas", lambda: _check_locations(personas, catalog), errors)
    if errors:
        return {"valid": False, "errors": errors}
    manifest = catalog.manifest
    return {"valid": True, "environment_id": manifest.environment_id,
            "environment_version": manifest.environment_version}


def _check_metadata(config, metadata_loader):
    """@brief 只读服务能力与凭据核验失败归属运行配置，不泄露凭据。"""
    from worldmock.configuration.model.model_metadata import load_active_metadata

    try:
        return load_active_metadata(config, metadata_loader=metadata_loader)
    except (ValueError, OSError) as error:
        raise EnvironmentInputError("config.toml", "RUN_CONFIG_INVALID", str(error)) from error


def _check_locations(personas, catalog) -> None:
    """@brief 全员人物引用和驿站要求复用纯加载的真实准入。"""
    from worldmock.configuration.inputs.environment import _require_parcel_station, _resolve_personas_locations

    homes, _, _ = _resolve_personas_locations(personas, catalog)
    for home_id in homes.values():
        _require_parcel_station(catalog, home_id)


def _checked(relative: str, operation, errors: list):
    """@brief 保存固定错误码和原因，登记失败的原因后接详情，继续检查其他独立输入。"""
    try:
        return operation()
    except (RegistrationError, EnvironmentInputError, OSError, ValueError) as error:
        if isinstance(error, RegistrationError):
            code, reason = error.code, error.message + (f" {error.detail}" if error.detail else "")
        elif isinstance(error, EnvironmentInputError):
            relative, code, reason = error.path, error.code, error.reason
        else:
            code, reason = type(error).__name__, str(error)
        logging.error("Environment validation failed for %s: %s", relative, reason)
        item = {"path": relative, "code": code, "reason": reason}
        if item not in errors:
            errors.append(item)
        return None
