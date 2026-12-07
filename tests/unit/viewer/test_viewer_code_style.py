"""@brief 运行查看器代码风格、单向依赖、遗留文件清理与引擎代码身份不变性门禁。"""

from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path

from worldmock.runtime.framework import setup as run_setup

ROOT = Path(__file__).resolve().parents[3]
VIEWER_ROOT = ROOT / "tools" / "run_viewer"
MAX_LINE_WIDTH = 120
MAX_FUNCTION_LINES = 50
MAX_PARAMETERS = 5
MAX_FILE_LINES = 2000
_CJK = re.compile(r"[\u4e00-\u9fff]")
_VIEWER_ERRORS = frozenset({
    "ViewerError",
    "ViewerBadRequestError",
    "ViewerForbiddenError",
    "ViewerNotFoundError",
    "ViewerSourceError",
})
_FORBIDDEN_STRINGS = (
    "Agent" + "Society",
    "agent" + "society2",
    "AGENTSOCIETY" + "_",
    "--project-" + "root",
    "custom/" + "agents",
    "custom." + "agents",
    "standalone " + "R" + "ay/" + "A" + "S2",
)
_LEGACY_PATHS = (
    "tools/run-viewer.html",
    "tools/run-viewer-activities.css",
    "tools/run-viewer-activities.js",
    "tools/run-viewer-assistant.js",
    "tools/run-viewer-context-view.js",
    "tools/run-viewer-context.css",
    "tools/run-viewer-context.js",
    "tools/run-viewer-index.js",
    "tools/run-viewer-wording.js",
    "tests/system/viewer/run_viewer_harness.cjs",
    "tests/system/viewer/run_viewer.test.cjs",
    "tests/system/viewer/run_viewer_activities.test.cjs",
    "tests/system/viewer/run_viewer_context.test.cjs",
    "tests/system/viewer/run_viewer_files.test.cjs",
    "tests/system/viewer/run_viewer_identity.test.cjs",
    "tests/system/viewer/run_viewer_wording.test.cjs",
    "tests/system/viewer/test_run_viewer.py",
)


def _viewer_python_files() -> list[Path]:
    """@brief 列出 tools/run_viewer 下全部 Python 源码文件。"""
    return [
        path for path in sorted(VIEWER_ROOT.rglob("*.py"))
        if "__pycache__" not in path.parts
    ]


def _parameter_count(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """@brief 计算函数入参数量（不计 self 与 cls）。"""
    args = node.args
    count = len(args.posonlyargs) + len(args.args) + len(args.kwonlyargs)
    count += 1 if args.vararg else 0
    count += 1 if args.kwarg else 0
    if args.args and args.args[0].arg in ("self", "cls"):
        count -= 1
    return count


def _caught_names(handler: ast.ExceptHandler) -> set[str]:
    """@brief 提取 except 子句声明捕获的异常类名。"""
    if handler.type is None:
        return set()
    if isinstance(handler.type, ast.Name):
        return {handler.type.id}
    if isinstance(handler.type, ast.Tuple):
        return {elt.id for elt in handler.type.elts if isinstance(elt, ast.Name)}
    return set()


def _is_pure_viewer_error_reraise(handler: ast.ExceptHandler) -> bool:
    """@brief 判断是否仅重抛已记录的 ViewerError 异常家族。"""
    names = _caught_names(handler)
    if not names or not names <= _VIEWER_ERRORS:
        return False
    return len(handler.body) == 1 and isinstance(handler.body[0], ast.Raise)


def _find_english_error_log(handler: ast.ExceptHandler) -> str | None:
    """@brief 校验 except 块是否调用英文 logging.error 或 logging.exception。"""
    for sub in ast.walk(handler):
        if not isinstance(sub, ast.Call) or not isinstance(sub.func, ast.Attribute):
            continue
        owner = sub.func.value
        if isinstance(owner, ast.Name) and owner.id in {"logging", "logger"} and sub.func.attr in {
            "error",
            "exception",
        }:
            if sub.args and isinstance(sub.args[0], ast.Constant) and isinstance(sub.args[0].value, str):
                msg = sub.args[0].value
                if not msg.strip() or _CJK.search(msg):
                    return "non-english log message"
            return None
    return "missing logging.error/exception"


def test_viewer_python_style_and_except_logging():
    """@brief tools/run_viewer 全部 Python 文件必须满足行宽、文件长、含装饰器函数长、入参、中文 Doxygen 与英文异常日志约束。"""
    files = _viewer_python_files()
    assert files, "tools/run_viewer must contain Python modules"
    violations: list[str] = []
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        if len(lines) > MAX_FILE_LINES:
            violations.append(f"{rel}: file length {len(lines)} > {MAX_FILE_LINES}")
        for idx, line in enumerate(lines, start=1):
            if len(line.rstrip()) > MAX_LINE_WIDTH:
                violations.append(f"{rel}:{idx}: line width {len(line.rstrip())} > {MAX_LINE_WIDTH}")
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start_line = node.decorator_list[0].lineno if node.decorator_list else node.lineno
                func_lines = (node.end_lineno or node.lineno) - start_line + 1
                if func_lines > MAX_FUNCTION_LINES:
                    violations.append(f"{rel}:{start_line}: {node.name} has {func_lines} > {MAX_FUNCTION_LINES} lines")
                if _parameter_count(node) > MAX_PARAMETERS:
                    violations.append(f"{rel}:{node.lineno}: {node.name} has > {MAX_PARAMETERS} parameters")
                doc = ast.get_docstring(node)
                if doc is None or "@brief" not in doc or not _CJK.search(doc):
                    violations.append(f"{rel}:{node.lineno}: {node.name} missing Chinese @brief Doxygen docstring")
            elif isinstance(node, ast.ExceptHandler):
                if _is_pure_viewer_error_reraise(node):
                    continue
                issue = _find_english_error_log(node)
                if issue is not None:
                    violations.append(f"{rel}:{node.lineno}: except handler {issue}")
    assert violations == [], "\n".join(violations)


def test_viewer_forbids_retired_framework_strings_and_engine_back_imports():
    """@brief tools/run_viewer 不含被禁框架名称，且 src/worldmock 绝不反向导入 tools.run_viewer。"""
    assert VIEWER_ROOT.is_dir()
    for path in sorted(VIEWER_ROOT.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix not in {".py", ".js", ".html", ".css"}:
            continue
        text = path.read_text(encoding="utf-8")
        for forbidden in _FORBIDDEN_STRINGS:
            assert forbidden not in text, f"{path.relative_to(ROOT)} contains forbidden string {forbidden!r}"

    for src_file in sorted((ROOT / "src" / "worldmock").rglob("*.py")):
        if "__pycache__" in src_file.parts:
            continue
        tree = ast.parse(src_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("tools"), f"{src_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                assert not node.module.startswith("tools"), f"{src_file} imports from {node.module}"


def test_legacy_viewer_and_cjs_files_are_deleted():
    """@brief 全部遗留 run-viewer*、.cjs 夹具与旧 test_run_viewer.py 均已彻底删除。"""
    for rel in _LEGACY_PATHS:
        assert not (ROOT / rel).exists(), f"Legacy file still exists: {rel}"
    assert list((ROOT / "tools").glob("run-viewer*")) == []
    assert list((ROOT / "tests" / "system" / "viewer").glob("*.cjs")) == []


def test_runtime_code_sha256_is_invariant_to_viewer_package(tmp_path, monkeypatch):
    """@brief runtime_code_sha256() 仅由 src 与依赖锁决定，tools/run_viewer 增删改动均不改变代码身份。"""
    project = tmp_path / "project"
    shutil.copytree(ROOT / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(ROOT / "pyproject.toml", project / "pyproject.toml")
    shutil.copy2(ROOT / "uv.lock", project / "uv.lock")

    monkeypatch.setattr(run_setup, "project_root", lambda: project)
    sha_without_viewer = run_setup.runtime_code_sha256()
    assert len(sha_without_viewer) == 64

    shutil.copytree(VIEWER_ROOT, project / "tools" / "run_viewer", ignore=shutil.ignore_patterns("__pycache__"))
    sha_with_viewer = run_setup.runtime_code_sha256()
    assert sha_with_viewer == sha_without_viewer
