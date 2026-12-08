"""실제 GitHub API 호출 테스트. RUN_LIVE_TESTS=1 일 때만 실행한다.

Windows 명령 프롬프트 (두 줄로 실행):
    set RUN_LIVE_TESTS=1
    pytest -m live -v
"""
import os
from pathlib import PurePosixPath

import pytest

from config import load_settings
from services.project_service import collect_repository_files
from utils.file_filter import ENV_TEMPLATES

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RUN_LIVE_TESTS") != "1", reason="RUN_LIVE_TESTS=1 일 때만 실행"),
]

DEMO_URL = "https://github.com/bestash1278/That-s-Mine"


def test_collect_demo_repository():
    result = collect_repository_files(DEMO_URL, load_settings())
    assert result.repo.full_name.lower() == "bestash1278/that-s-mine"
    assert len(result.commit.sha) == 40
    assert result.files, "수집된 파일이 있어야 한다"
    paths = {f.path for f in result.files}
    names = {PurePosixPath(p).name for p in paths}
    # 실제 .env 계열 파일은 없어야 한다. 빈 양식(.env.example 등)은 설계상 허용.
    assert not any(n.startswith(".env") and n not in ENV_TEMPLATES for n in names)
    # 민감정보로 제외된 파일은 수집 목록에 없어야 한다.
    sensitive = {e.path for e in result.excluded if e.reason in ("SENSITIVE_PATH", "SENSITIVE_CONTENT")}
    assert not (sensitive & paths)
    assert any(p.endswith(".java") for p in paths)
