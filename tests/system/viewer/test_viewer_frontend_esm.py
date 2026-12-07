"""@brief 使用真实 Node.js 运行前端原生 ES Module 测试并校验静态页面约束。"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
STATIC_DIR = ROOT / "tools" / "run_viewer" / "static"


@pytest.mark.requires_node
def test_viewer_frontend_es_modules():
    """@brief 调用真实 node --test 加载并验证 tools/run_viewer/static/*.js 原生 ES 模块。"""
    node = shutil.which("node")
    assert node is not None, "Node.js is required to test viewer ES modules"
    test_file = Path(__file__).with_name("viewer_frontend.test.mjs")
    result = subprocess.run(
        [node, "--test", str(test_file)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_viewer_static_html_has_no_hint_banner_or_external_cdn():
    """@brief index.html 通过 ES Module 加载 app.js，不含 .hint 说明横幅与外部 CDN 链接。"""
    html_path = STATIC_DIR / "index.html"
    css_path = STATIC_DIR / "styles.css"
    assert html_path.is_file() and css_path.is_file()
    html = html_path.read_text(encoding="utf-8")
    css = css_path.read_text(encoding="utf-8")

    assert re.search(r'<script[^>]+type=["\']module["\'][^>]+src=["\']/static/app\.js["\']', html)
    assert not re.search(r'class=["\'][^"\']*\bhint\b', html)
    assert not re.search(r'(?m)^\s*\.hint\b', css)
    assert not re.search(r'(?:src|href)=["\'](?:https?:)?//', html, re.IGNORECASE)
