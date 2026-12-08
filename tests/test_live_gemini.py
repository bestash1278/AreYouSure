"""실제 Gemini API 호출 테스트. RUN_LIVE_TESTS=1 이고 GEMINI_API_KEY가 있을 때만 실행 (요청 1~2회)."""
import os

import pytest

from config import load_settings
from schemas.evaluation_schema import AnswerEvaluationResult
from scripts.check_ai import VARIABLES
from services.ai_service import AIService, CallBudget, create_provider

SETTINGS = load_settings()
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("RUN_LIVE_TESTS") != "1" or not SETTINGS.gemini_api_key,
                       reason="RUN_LIVE_TESTS=1 이고 GEMINI_API_KEY가 있을 때만 실행"),
]


def test_gemini_structured_answer_evaluation():
    svc = AIService(create_provider(SETTINGS), prompt_version=SETTINGS.prompt_version,
                    timeout_s=SETTINGS.limits.ai_timeout_s)
    result = svc.run("answer_evaluation", VARIABLES, AnswerEvaluationResult, budget=CallBudget(limit=2))
    # 연결과 구조화 응답·Pydantic 검증 통과까지만 확인한다.
    # 근거 라인의 정확성은 validator(5번 항목)와 10단계 검증에서 다룬다.
    assert isinstance(result.data, AnswerEvaluationResult)
    assert result.meta.attempts <= 2
