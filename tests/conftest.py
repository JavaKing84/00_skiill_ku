"""共享 pytest fixture。

`tmp` 是本仓库各测试文件统一使用的临时目录 fixture 名（见 test_ksk_legacy_video.py、
test_quality_review.py、test_scenarios.py 的函数签名）。此前仓库没有 conftest.py，
导致这些用例 setup 阶段直接报 "fixture 'tmp' not found"。这里把它定义为 tmp_path 的别名，
保持测试代码不变。
"""
from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def tmp(tmp_path: Path) -> Path:
    """临时目录（tmp_path 的别名，供历史测试签名使用）。"""
    return tmp_path
