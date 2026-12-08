"""8단계 8·9번: 질문 정규화·중복, 면접 설정 검증, 유형별 코드 선택, 기본 질문 계획 (모의 AI, DB 없음)."""
import json

import pytest

from services import code_analyzer as ca
from services.ai_service import AIService, CallBudget
from services.project_service import CollectedFile
from services.providers.mock_provider import MockProvider
from services.question_service import InterviewSettings, plan_base_questions, select_question_chunks
from tests.test_analysis import GRADLE, JAVA
from utils.errors import AIBudgetExceededError, AIResponseFormatError
from utils.text import is_duplicate, normalize, similarity

TEST_JAVA = "class UserServiceTest {\n  void login() { assertThrows(Exception.class, () -> x()); }\n}"
README = "# Demo\n설명 문서"


def docs():
    files = [("backend/build.gradle", GRADLE, "config"), ("src/main/java/demo/UserService.java", JAVA, "java"),
             ("src/test/java/demo/UserServiceTest.java", TEST_JAVA, "java"), ("README.md", README, "markdown")]
    return ca.build_docs([CollectedFile(p, "0" * 40, len(t), lang, t) for p, t, lang in files])


ANALYSIS = {"summary": "로그인 서비스", "tech_stack": [{"name": "Spring Boot", "category": "FRAMEWORK", "status": "확인",
            "evidence": [{"file_path": "backend/build.gradle"}]}],
            "features": [{"name": "로그인", "description": "이메일 로그인", "status": "확인",
                          "evidence": [{"file_path": "src/main/java/demo/UserService.java"}]}]}


def q(no, content, chunk_ids, category="SOURCE_CODE", files=None):
    return {"plan_no": no, "category": category, "content": content, "intent": "의도",
            "expected_points": ["핵심"], "target_chunk_ids": chunk_ids, "related_files": files or []}


def svc(*responses):
    provider = MockProvider({"question_generation": [json.dumps({"questions": r}, ensure_ascii=False) for r in responses]})
    return AIService(provider), provider


# ---------- 정규화·중복 ----------
def test_normalize_and_duplicate():
    assert normalize("  UserService.login()은?  ") == "userservice login 은"
    a = "UserService.login()에서 사용자가 없을 때 어떻게 처리하나요?"
    assert is_duplicate("UserService.login() 에서 사용자가 없을 때 어떻게 처리하나요", [a])
    assert not is_duplicate("build.gradle에 선언된 Spring Boot 플러그인의 역할은?", [a])
    assert similarity(a, a) == 1.0 and similarity("", a) == 0.0


@pytest.mark.parametrize("args", [("X", "NORMAL", 5), ("COMPREHENSIVE", "X", 5), ("COMPREHENSIVE", "NORMAL", 7)])
def test_settings_validation(args):
    with pytest.raises(ValueError):
        InterviewSettings(*args)


# ---------- 유형별 코드 선택 ----------
def test_select_chunks_prefers_relevant_code_and_skips_tests():
    d = docs()
    problem = select_question_chunks(d, "PROBLEM_SOLVING", set())
    assert any("orElseThrow" in c.text or "throw new" in c.text for c in problem)
    assert all("Test" not in c.path for c in problem[:2])
    tech = select_question_chunks(d, "TECH_STACK", set())
    assert tech[0].path == "backend/build.gradle"
    tiny = select_question_chunks(d, "SOURCE_CODE", set(), budget=len(problem[0].render()) + 50)
    assert len(tiny) == 1  # 예산 안에서만 고른다


# ---------- 기본 질문 계획 ----------
def _ids(d, itype="COMPREHENSIVE"):
    return [c.chunk_id for c in select_question_chunks(d, itype, set())]


def test_plan_valid_questions():
    d = docs()
    ids = _ids(d)
    ai, provider = svc([q(1, "UserService.login()에서 사용자가 없을 때 처리 흐름을 설명해 주세요.", [ids[0]],
                          files=["src/main/java/demo/UserService.java", "src/Ghost.java"]),
                        q(2, "build.gradle의 플러그인 설정이 애플리케이션 실행에 어떤 영향을 주나요?", [ids[-1]], "TECH_STACK"),
                        q(3, "logout 메서드가 세션 저장소에서 사용자를 제거하는 이유는 무엇인가요?", [ids[0]])])
    report = plan_base_questions(d, ANALYSIS, InterviewSettings("COMPREHENSIVE", "NORMAL", 3), ai)
    assert [x["plan_no"] for x in report.questions] == [1, 2, 3]
    assert report.questions[0]["related_files"] == ["src/main/java/demo/UserService.java"]  # 없는 파일 제거
    assert report.questions[0]["normalized_text"] and report.ai_calls == 1
    user = provider.calls[0]["user"]
    assert "종합 면접" in user and "보통" in user and "Spring Boot" in user and "[chunk_id:" in user


def test_plan_rejects_invalid_then_fills_with_second_call():
    d = docs()
    ids = _ids(d)
    first = [q(1, "존재하지 않는 조각을 근거로 만든 질문입니다. 설명해 주세요.", ["99:1-5"]),
             q(2, "UserService.login()에서 사용자가 없을 때 처리 흐름을 설명해 주세요.", [ids[0]]),
             q(3, "UserService.login() 에서 사용자가 없을 때 처리 흐름을 설명해 주세요", [ids[0]])]  # 중복
    second = [q(1, "비밀번호가 일치하지 않을 때 어떤 예외가 발생하고 어디서 처리되나요?", [ids[0]]),
              q(2, "logout 메서드가 세션 저장소에서 사용자를 제거하는 이유는 무엇인가요?", [ids[0]])]
    ai, provider = svc(first, second)
    report = plan_base_questions(d, ANALYSIS, InterviewSettings("COMPREHENSIVE", "NORMAL", 3), ai)
    assert len(report.questions) == 3 and len(provider.calls) == 2
    assert report.rejected == {"NO_VALID_CHUNK": 1, "DUPLICATE": 1}


def test_plan_fixes_category_for_single_type_interview():
    d = docs()
    ids = _ids(d, "SOURCE_CODE")
    ai, _ = svc([q(1, "UserService.login()에서 사용자가 없을 때 처리 흐름을 설명해 주세요.", [ids[0]], "TECH_STACK"),
                 q(2, "logout 메서드가 세션 저장소에서 사용자를 제거하는 이유는 무엇인가요?", [ids[0]]),
                 q(3, "비밀번호가 일치하지 않을 때 어떤 예외가 발생하고 어디서 처리되나요?", [ids[0]])])
    report = plan_base_questions(d, ANALYSIS, InterviewSettings("SOURCE_CODE", "HARD", 3), ai)
    assert {x["category"] for x in report.questions} == {"SOURCE_CODE"}
    assert report.rejected == {"CATEGORY_FIXED": 1}


def test_plan_fails_when_not_enough_questions():
    d = docs()
    ids = _ids(d)
    one = [q(1, "UserService.login()에서 사용자가 없을 때 처리 흐름을 설명해 주세요.", [ids[0]])]
    ai, _ = svc(one, one)
    with pytest.raises(AIResponseFormatError):
        plan_base_questions(d, ANALYSIS, InterviewSettings("COMPREHENSIVE", "NORMAL", 3), ai)


def test_plan_respects_call_budget():
    d = docs()
    ai, _ = svc([q(1, "UserService.login()에서 사용자가 없을 때 처리 흐름을 설명해 주세요.", ["99:1-2"])])
    with pytest.raises(AIBudgetExceededError):
        plan_base_questions(d, ANALYSIS, InterviewSettings("COMPREHENSIVE", "NORMAL", 3), ai, budget=CallBudget(limit=1))
