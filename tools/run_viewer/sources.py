"""@brief 运行目录与导出目录严格只读数据源适配器及按需正文水合。"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import tomllib
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from worldmock.recording_engine.storage.observation_parts import (
    DAY_PART_KEY,
    WHOLE_PART_KEYS,
    rehydrate_observation,
)
from worldmock.recording_engine.storage.store import EVENT_PAGE_SIZE
from worldmock.runtime.monitoring.status import read_status

from tools.run_viewer.models import (
    RawEventRecord,
    SourceIdentity,
    ViewerError,
    ViewerNotFoundError,
    ViewerSourceError,
)

#: 冻结素材中人物人设文件的路径匹配模式。
_PERSONA_ASSET_RE = re.compile(r"personas/[^/]+\.toml")
#: 导出末尾探测单次读取块大小（字节）。
_TAIL_CHUNK_BYTES = 65536
#: 不可变源目录人物显示名内存缓存，避免视口平移缩放反复读盘解析 TOML。
_AGENT_NAMES_CACHE: dict[tuple[str, str, str], dict[int, str]] = {}
_AGENT_NAMES_CACHE_LIMIT = 64


def _parse_epoch_seconds(value: Any, label: str) -> int:
    """@brief 将整数纪元秒或 ISO 时间字符串统一转换为整秒 UTC epoch。"""
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as error:
            logging.error("Invalid %s timestamp: %s", label, value)
            raise ViewerSourceError(f"Invalid {label} timestamp") from error
        if moment.tzinfo is None:
            logging.error("Missing timezone on %s timestamp: %s", label, value)
            raise ViewerSourceError(f"Missing timezone on {label} timestamp")
        return int(moment.timestamp())
    logging.error("Unsupported %s timestamp value: %r", label, value)
    raise ViewerSourceError(f"Invalid {label} timestamp")


def _parse_agent_ids(raw_ids: Any) -> tuple[int, ...]:
    """@brief 校验并生成升序去重的人物编号元组。"""
    if not isinstance(raw_ids, list):
        logging.error("Manifest agent_ids must be a list")
        raise ViewerSourceError("Manifest agent_ids must be a list")
    parsed: list[int] = []
    for item in raw_ids:
        if type(item) is not int or item <= 0:
            logging.error("Invalid agent_id in manifest: %r", item)
            raise ViewerSourceError("Invalid agent_id in manifest")
        parsed.append(item)
    return tuple(sorted(set(parsed)))


def _parse_window(window: Any) -> tuple[str, int, int]:
    """@brief 校验并返回运行时区名称与窗口起止整秒。"""
    if not isinstance(window, Mapping):
        logging.error("Manifest window must be an object")
        raise ViewerSourceError("Manifest window must be an object")
    tz_name = window.get("timezone")
    if not isinstance(tz_name, str) or not tz_name.strip():
        logging.error("Manifest window.timezone is missing")
        raise ViewerSourceError("Manifest window.timezone is missing")
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        logging.error("Invalid manifest timezone %s: %s", tz_name, error)
        raise ViewerSourceError(f"Invalid manifest timezone: {tz_name}") from error
    start = _parse_epoch_seconds(window.get("start"), "window.start")
    end = _parse_epoch_seconds(window.get("end"), "window.end")
    return tz_name, start, end


def _build_export_identity(root: Path, manifest: dict[str, Any]) -> SourceIdentity:
    """@brief 解析并校验导出目录清单，构建导出数据源身份。"""
    run_manifest = manifest["frozen_run_manifest"]
    events_rel = manifest.get("artifacts", {}).get("events", {}).get("path")
    events_path = (root / str(events_rel)).resolve()
    if not events_path.is_relative_to(root) or not events_path.is_file():
        logging.error("Export events file is missing or outside root: %s", events_rel)
        raise ViewerSourceError("Export events file is missing")
    run_id = manifest.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        logging.error("Export manifest lacks run_id")
        raise ViewerSourceError("Export manifest lacks run_id")
    if run_manifest.get("run_id") not in (None, run_id):
        logging.error("Export frozen_run_manifest run_id disagrees with export manifest")
        raise ViewerSourceError("Export frozen_run_manifest run_id mismatch")
    tz_name, win_start, win_end = _parse_window(manifest.get("window") or run_manifest.get("window"))
    group_id = manifest.get("source_group_id") or run_manifest.get("source_group_id") or run_id
    return SourceIdentity(
        source_kind="export", root=root, run_id=run_id, source_group_id=str(group_id),
        timezone=tz_name, window_start=win_start, window_end=win_end,
        agent_ids=_parse_agent_ids(run_manifest.get("agent_ids")),
        run_manifest=run_manifest, export_manifest=manifest,
    )


def _build_run_identity(root: Path, manifest: dict[str, Any]) -> SourceIdentity:
    """@brief 解析并校验运行目录清单与足迹库，构建运行数据源身份。"""
    if not (root / "footprints.sqlite").is_file():
        logging.error("Run directory lacks footprints.sqlite: %s", root)
        raise ViewerSourceError("Run directory lacks footprints.sqlite")
    run_id = manifest.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        logging.error("Run manifest lacks run_id")
        raise ViewerSourceError("Run manifest lacks run_id")
    tz_name, win_start, win_end = _parse_window(manifest.get("window"))
    group_id = manifest.get("source_group_id") or run_id
    return SourceIdentity(
        source_kind="run", root=root, run_id=run_id, source_group_id=str(group_id),
        timezone=tz_name, window_start=win_start, window_end=win_end,
        agent_ids=_parse_agent_ids(manifest.get("agent_ids")),
        run_manifest=manifest, export_manifest=None,
    )


def detect_source(target_dir: Path) -> SourceIdentity:
    """@brief 识别目标目录为导出目录或运行目录，校验关键元数据并返回 SourceIdentity。"""
    root = Path(target_dir).resolve()
    manifest_path = root / "manifest.json"
    if not root.is_dir() or not manifest_path.is_file():
        logging.error("Target directory or manifest.json does not exist: %s", root)
        raise ViewerSourceError(f"Target directory or manifest.json does not exist: {root}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        logging.error("Failed to read manifest.json in %s: %s", root, error)
        raise ViewerSourceError("Failed to read manifest.json") from error
    if not isinstance(manifest, dict):
        logging.error("manifest.json must be a JSON object: %s", root)
        raise ViewerSourceError("manifest.json must be a JSON object")
    artifacts = manifest.get("artifacts")
    has_export_events = isinstance(artifacts, Mapping) and isinstance(
        (artifacts.get("events") or {}).get("path") if isinstance(artifacts.get("events"), Mapping) else None, str
    )
    if isinstance(manifest.get("frozen_run_manifest"), dict) and has_export_events:
        return _build_export_identity(root, manifest)
    if (root / "footprints.sqlite").is_file():
        return _build_run_identity(root, manifest)
    logging.error("Directory is neither a valid export nor a valid run directory: %s", root)
    raise ViewerSourceError("Directory is neither a valid export nor a valid run directory")


def _open_run_ro(root: Path) -> sqlite3.Connection:
    """@brief 以严格 URI 只读与 PRAGMA query_only=ON 打开运行目录 footprints.sqlite。"""
    db_path = (root / "footprints.sqlite").resolve()
    try:
        conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as error:
        logging.error("Failed to open footprints.sqlite read-only: %s", error)
        raise ViewerSourceError("Failed to open footprints.sqlite read-only") from error
    try:
        conn.execute("PRAGMA query_only=ON;")
    except sqlite3.Error as error:
        conn.close()
        logging.error("Failed to enforce query_only on footprints.sqlite: %s", error)
        raise ViewerSourceError("Failed to enforce query_only on footprints.sqlite") from error
    return conn


def _events_file_path(identity: SourceIdentity) -> Path:
    """@brief 解析导出目录的 events.jsonl 绝对路径。"""
    assert identity.export_manifest is not None
    rel_path = identity.export_manifest["artifacts"]["events"]["path"]
    return (identity.root / rel_path).resolve()


def _read_last_complete_json_line(fh: Any, file_size: int) -> dict[str, Any] | None:
    """@brief 从文件末尾反向定位最后一条完整换行结束的 JSON 事件对象。"""
    if file_size <= 0:
        return None
    end_pos = file_size
    while end_pos > 0:
        start_pos = max(0, end_pos - _TAIL_CHUNK_BYTES)
        fh.seek(start_pos)
        buf = fh.read(end_pos - start_pos)
        last_nl = buf.rfind(b"\n")
        if last_nl == -1:
            end_pos = start_pos
            continue
        prev_nl = buf.rfind(b"\n", 0, last_nl)
        while prev_nl == -1 and start_pos > 0:
            next_start = max(0, start_pos - _TAIL_CHUNK_BYTES)
            fh.seek(next_start)
            prefix = fh.read(start_pos - next_start)
            buf = prefix + buf
            last_nl += len(prefix)
            start_pos = next_start
            prev_nl = buf.rfind(b"\n", 0, last_nl)
        raw_line = buf[prev_nl + 1:last_nl].rstrip(b"\r")
        if raw_line.strip():
            return dict(json.loads(raw_line.decode("utf-8")))
        end_pos = start_pos + last_nl
    return None


def _scan_export_event_id(events_path: Path, target_seq: int) -> str | None:
    """@brief 在导出 events.jsonl 中顺序定位指定 event_seq 对应的 event_id。"""
    with events_path.open("rb") as fh:
        for line in fh:
            if not line.endswith(b"\n"):
                break
            raw = line.rstrip(b"\r\n")
            if not raw:
                continue
            item = json.loads(raw.decode("utf-8"))
            seq = int(item.get("event_seq", 0))
            if seq == target_seq:
                return str(item.get("event_id"))
            if seq > target_seq:
                return None
    return None


def _probe_export_head(identity: SourceIdentity, check_seq: int | None) -> dict[str, Any]:
    """@brief 探测导出目录 events.jsonl 的首条身份、末条完整序号及校验位身份。"""
    events_path = _events_file_path(identity)
    try:
        with events_path.open("rb") as fh:
            first_line = fh.readline()
            if not first_line or not first_line.endswith(b"\n"):
                return {"first_event_id": None, "latest_seq": 0, "check_event_id": None}
            first_obj = json.loads(first_line.rstrip(b"\r\n").decode("utf-8"))
            first_seq, first_id = int(first_obj["event_seq"]), str(first_obj["event_id"])
            fh.seek(0, 2)
            last_obj = _read_last_complete_json_line(fh, fh.tell())
        if last_obj is None:
            return {"first_event_id": None, "latest_seq": 0, "check_event_id": None}
        latest_seq, latest_id = int(last_obj["event_seq"]), str(last_obj["event_id"])
        check_id: str | None = None
        if check_seq is not None and check_seq > 0:
            if check_seq == first_seq:
                check_id = first_id
            elif check_seq == latest_seq:
                check_id = latest_id
            elif check_seq < latest_seq:
                check_id = _scan_export_event_id(events_path, check_seq)
        return {"first_event_id": first_id, "latest_seq": latest_seq, "check_event_id": check_id}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        logging.error("Failed to probe export events.jsonl: %s", error)
        raise ViewerSourceError("Failed to probe export events.jsonl") from error


def probe_source_head(identity: SourceIdentity, check_seq: int | None = None) -> dict[str, Any]:
    """@brief 探测数据源首条事件身份、最新事件序号与指定校验序号的事件身份。"""
    if identity.source_kind == "export":
        return _probe_export_head(identity, check_seq)
    conn = _open_run_ro(identity.root)
    try:
        first_row = conn.execute("SELECT event_id FROM events ORDER BY event_seq ASC LIMIT 1").fetchone()
        last_row = conn.execute("SELECT event_seq FROM events ORDER BY event_seq DESC LIMIT 1").fetchone()
        check_id = None
        if check_seq is not None and check_seq > 0:
            chk_row = conn.execute("SELECT event_id FROM events WHERE event_seq = ?", (check_seq,)).fetchone()
            check_id = str(chk_row[0]) if chk_row else None
        return {
            "first_event_id": str(first_row[0]) if first_row else None,
            "latest_seq": int(last_row[0]) if last_row else 0,
            "check_event_id": check_id,
        }
    except sqlite3.Error as error:
        logging.error("Failed to probe run database head: %s", error)
        raise ViewerSourceError("Failed to probe run database head") from error
    finally:
        conn.close()


def _iter_run_events(identity: SourceIdentity, after_seq: int, byte_cursor: int) -> tuple[list[RawEventRecord], int]:
    """@brief 从运行目录 footprints.sqlite 分页读取不超过 EVENT_PAGE_SIZE 条事件后立即释放读锁。"""
    conn = _open_run_ro(identity.root)
    try:
        rows = conn.execute(
            "SELECT body FROM events WHERE event_seq > ? ORDER BY event_seq ASC LIMIT ?",
            (after_seq, EVENT_PAGE_SIZE),
        ).fetchall()
        records = [
            RawEventRecord(event=json.loads(row[0]), byte_offset=None, byte_length=None)
            for row in rows
        ]
        return records, byte_cursor
    except (sqlite3.Error, json.JSONDecodeError) as error:
        logging.error("Failed to read events page from run database: %s", error)
        raise ViewerSourceError("Failed to read events page from run database") from error
    finally:
        conn.close()


def _iter_export_events(identity: SourceIdentity, after_seq: int, byte_cursor: int) -> tuple[list[RawEventRecord], int]:
    """@brief 从导出目录 events.jsonl 的 byte_cursor 处续读一页完整换行事件。"""
    events_path = _events_file_path(identity)
    records: list[RawEventRecord] = []
    cursor = max(0, byte_cursor)
    try:
        with events_path.open("rb") as fh:
            fh.seek(cursor)
            while len(records) < EVENT_PAGE_SIZE:
                offset = fh.tell()
                line = fh.readline()
                if not line or not line.endswith(b"\n"):
                    break
                cursor = offset + len(line)
                raw = line.rstrip(b"\r\n")
                if not raw:
                    continue
                event = json.loads(raw.decode("utf-8"))
                if int(event.get("event_seq", 0)) > after_seq:
                    records.append(RawEventRecord(event=event, byte_offset=offset, byte_length=len(raw)))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        logging.error("Failed to iterate export events.jsonl at offset %d: %s", cursor, error)
        raise ViewerSourceError("Failed to iterate export events.jsonl") from error
    return records, cursor


def iter_source_events(
    identity: SourceIdentity, after_seq: int, byte_cursor: int = 0,
) -> tuple[list[RawEventRecord], int]:
    """@brief 增量迭代一页（至多 EVENT_PAGE_SIZE 条）原始事件与下一续扫字节游标。"""
    if identity.source_kind == "export":
        return _iter_export_events(identity, after_seq, byte_cursor)
    return _iter_run_events(identity, after_seq, byte_cursor)


def _needs_part_rehydration(data: Any) -> bool:
    """@brief 判断观察事件载荷是否携带待换回的 sha256 观察分件引用。"""
    if not isinstance(data, Mapping):
        return False
    day_val = data.get(DAY_PART_KEY)
    if isinstance(day_val, list) and day_val and all(isinstance(item, str) for item in day_val):
        return True
    return any(isinstance(data.get(key), str) for key in WHOLE_PART_KEYS)


def _read_run_raw_event(identity: SourceIdentity, event_seq: int) -> dict[str, Any]:
    """@brief 从运行目录读取单条完整事件；若为分件形态观察则调用 rehydrate_observation 换回原表。"""
    conn = _open_run_ro(identity.root)
    try:
        row = conn.execute("SELECT body FROM events WHERE event_seq = ?", (event_seq,)).fetchone()
        if row is None:
            logging.error("Event %d not found in run database", event_seq)
            raise ViewerNotFoundError(f"Event {event_seq} not found")
        event = json.loads(row[0])
        if event.get("event_type") == "observation" and _needs_part_rehydration(event.get("data")):
            event["data"] = rehydrate_observation(event["data"], conn)
        return dict(event)
    except ViewerError:
        raise
    except Exception as error:
        logging.error("Failed to read raw event %d from run database: %s", event_seq, error)
        raise ViewerSourceError(f"Failed to read event {event_seq}") from error
    finally:
        conn.close()


def _read_export_raw_event(
    identity: SourceIdentity, event_seq: int, byte_offset: int | None, byte_length: int | None,
) -> dict[str, Any]:
    """@brief 按精确字节切片或扫描方式从导出目录 events.jsonl 读取单条事件原文。"""
    events_path = _events_file_path(identity)
    try:
        with events_path.open("rb") as fh:
            if byte_offset is not None and byte_length is not None:
                fh.seek(byte_offset)
                raw = fh.read(byte_length)
                if len(raw) != byte_length:
                    logging.error("Event %d slice truncated in events.jsonl", event_seq)
                    raise ViewerSourceError(f"Event {event_seq} slice truncated in events.jsonl")
                event = json.loads(raw.decode("utf-8"))
                if int(event.get("event_seq", -1)) != event_seq:
                    logging.error("Event %d slice sequence mismatch", event_seq)
                    raise ViewerSourceError(f"Event {event_seq} slice sequence mismatch")
                return dict(event)
            for line in fh:
                raw = line.rstrip(b"\r\n")
                if not raw:
                    continue
                event = json.loads(raw.decode("utf-8"))
                if int(event.get("event_seq", -1)) == event_seq:
                    return dict(event)
    except ViewerError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        logging.error("Failed to read raw event %d from export file: %s", event_seq, error)
        raise ViewerSourceError(f"Failed to read event {event_seq}") from error
    logging.error("Event %d not found in export events.jsonl", event_seq)
    raise ViewerNotFoundError(f"Event {event_seq} not found")


def read_raw_event(
    identity: SourceIdentity,
    event_seq: int,
    byte_offset: int | None = None,
    byte_length: int | None = None,
) -> dict[str, Any]:
    """@brief 按需读取并水合单条事件的完整 JSON 原文。"""
    if identity.source_kind == "export":
        return _read_export_raw_event(identity, event_seq, byte_offset, byte_length)
    return _read_run_raw_event(identity, event_seq)


def _names_from_frozen_personas(identity: SourceIdentity) -> dict[int, str]:
    """@brief 从运行清单冻结的 personas/*.toml 素材读取人物名称。"""
    names: dict[int, str] = {}
    assets = identity.run_manifest.get("environment_assets")
    if not isinstance(assets, Mapping):
        return names
    assets_root = (identity.root / "assets").resolve()
    for asset_key, ref in assets.items():
        if not _PERSONA_ASSET_RE.fullmatch(str(asset_key)) or not isinstance(ref, Mapping):
            continue
        sha256 = ref.get("sha256")
        if not isinstance(sha256, str) or not sha256:
            continue
        raw_path = assets_root / sha256
        if raw_path.is_symlink():
            continue
        path = raw_path.resolve()
        if not path.is_relative_to(assets_root) or not path.is_file():
            continue
        try:
            payload = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            logging.error("Failed to read persona asset %s: %s", asset_key, error)
            continue
        agent_id, name = payload.get("agent_id"), payload.get("name")
        if type(agent_id) is int and isinstance(name, str) and name.strip():
            names[agent_id] = name.strip()
    return names


def _names_from_world_state(identity: SourceIdentity) -> dict[int, str]:
    """@brief 从运行库 world_state 或导出清单 checkpoint 补充读取人物名称。"""
    state: Mapping[str, Any] | None = None
    if identity.source_kind == "export" and isinstance(identity.export_manifest, Mapping):
        checkpoint = identity.export_manifest.get("checkpoint")
        if isinstance(checkpoint, Mapping) and isinstance(checkpoint.get("state"), Mapping):
            state = checkpoint["state"]
    elif identity.source_kind == "run":
        conn = _open_run_ro(identity.root)
        try:
            row = conn.execute("SELECT body FROM world_state WHERE singleton = 1").fetchone()
            state = json.loads(row[0]) if row else None
        except (sqlite3.Error, json.JSONDecodeError) as error:
            logging.error("Failed to read agent names from world_state: %s", error)
        finally:
            conn.close()
    if not isinstance(state, Mapping) or not isinstance(state.get("agents"), Mapping):
        return {}
    result: dict[int, str] = {}
    for raw_key, info in state["agents"].items():
        if isinstance(info, Mapping) and isinstance(info.get("name"), str) and info["name"].strip():
            aid = info.get("agent_id")
            resolved_id = aid if type(aid) is int else (int(raw_key) if str(raw_key).isdigit() else None)
            if resolved_id is not None:
                result[resolved_id] = info["name"].strip()
    return result


def read_agent_names(identity: SourceIdentity) -> dict[int, str]:
    """@brief 读取全部参与人物的显示姓名映射（优先冻结人设表，缺省补全 agent <id> 并缓存结果）。"""
    cache_key = (str(identity.root), identity.run_id, identity.source_kind)
    cached = _AGENT_NAMES_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)
    names = _names_from_frozen_personas(identity)
    missing_ids = [aid for aid in identity.agent_ids if aid not in names]
    if missing_ids:
        fallback_names = _names_from_world_state(identity)
        for aid in missing_ids:
            if aid in fallback_names:
                names[aid] = fallback_names[aid]
    for aid in identity.agent_ids:
        names.setdefault(aid, f"agent {aid}")
    ordered = {aid: names[aid] for aid in sorted(names)}
    if len(_AGENT_NAMES_CACHE) >= _AGENT_NAMES_CACHE_LIMIT:
        _AGENT_NAMES_CACHE.pop(next(iter(_AGENT_NAMES_CACHE)))
    _AGENT_NAMES_CACHE[cache_key] = ordered
    return dict(ordered)


def read_liveness_status(identity: SourceIdentity) -> dict[str, Any] | None:
    """@brief 读取运行目录实时活性与心跳状态，导出目录固定返回 None。"""
    if identity.source_kind != "run":
        return None
    try:
        status_data = read_status(identity.root)
    except (sqlite3.Error, OSError) as error:
        logging.error("Failed to read liveness status from run directory: %s", error)
        raise ViewerSourceError("Failed to read run liveness status") from error
    except Exception as error:
        logging.error("Run liveness status unavailable: %s", error)
        return None
    return {
        "liveness": status_data.get("liveness"),
        "runtime": status_data.get("runtime"),
        "heartbeat": status_data.get("heartbeat"),
        "waiting_for_model_since": status_data.get("waiting_for_model_since"),
    }


def read_agent_memory_md(identity: SourceIdentity, agent_id: int) -> str | None:
    """@brief 读取指定人物工作区 MEMORY.md 原文，不存在时返回 None。"""
    path = identity.root / "agents" / f"agent_{agent_id:04d}" / "MEMORY.md"
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        logging.error("Failed to read MEMORY.md for agent %d: %s", agent_id, error)
        return None
