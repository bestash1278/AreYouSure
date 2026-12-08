"""8단계 8·9번: 면접 시작(질문 계획 저장)과 진행 상태 조회 — DB 사용(사용자 PC에서 실행)."""
import json

import pytest

pytest.importorskip("sqlalchemy")

from database import repository as repo  # noqa: E402
from database.connection import Database  # noqa: E402
from services import code_analyzer as ca  # noqa: E402
from services.ai_service import AIService  # noqa: E402
from services.interview_service import call_limit, get_progress, start_interview  # noqa: E402
from services.project_service import _collection_from_db  # noqa: E402
from services.providers.mock_provider import MockProvider  # noqa: E402
from services.question_service import InterviewSettings, select_question_chunks  # noqa: E402
from tests.test_ui_pages import seed  # noqa: E402
from utils.errors import AIResponseFormatError, AnalysisNotReadyError  # noqa: E402

CONTENTS = [
    "UserService.login()에서 사용자가 없을 때 처리 흐름을 설명해 주세요.",
    "비밀번호가 일치하지 않을 때 어떤 예외가 발생하고 어디서 처리되나요?",
    "logout 메서드가 세션 저장소에서 사용자를 제거하는 이유는 무엇인가요?",
    "build.gradle의 플러그인 설정이 애플리케이션 실행에 어떤 영향을 주나요?",
    "UserRepository를 생성자 주입으로 받는 방식의 장점은 무엇인가요?",
]


def plan_json(db, project_id, n, itype="COMPREHENSIVE"):
    aid = repo.latest_analysis_id(db, project_id)
    d = ca.build_docs(_collection_from_db(repo.load_collection_parts(db, aid)).files)
    cid = select_question_chunks(d, itype, set())[0].chunk_id
    qs = [{"plan_no": i + 1, "category": "SOURCE_CODE", "content": CONTENTS[i], "intent": "의도",
           "expected_points": ["핵심"], "target_chunk_ids": [cid], "related_files": ["src/UserService.java"]}
          for i in range(n)]
    return json.dumps({"questions": qs}, ensure_ascii=False)


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / "iv.db"
    pid = seed(path)
    db = Database(path)
    yield db, pid
    db.dispose()


def test_start_interview_saves_plan_and_first_question(setup):
    db, pid = setup
    ai = AIService(MockProvider({"question_generation": [plan_json(db, pid, 3)]}))
    iid = start_interview(db, ai, pid, InterviewSettings("COMPREHENSIVE", "NORMAL", 3, True))
    iv = repo.get_interview_detail(db, iid)
    assert iv.status == "IN_PROGRESS" and iv.total_questions == 3 and iv.ai_call_count == 1
    assert [(q.status, q.order_no, q.plan_no) for q in iv.questions] == [("ASKED", 1, 1), ("PLANNED", None, 2), ("PLANNED", None, 3)]
    assert iv.questions[0].expected_points_json == ["핵심"] and iv.questions[0].target_chunks_json
    assert iv.ai_model == "mock-model"
    p = get_progress(db, iid)
    assert (p.current_no, p.total, p.answered, p.percent) == (1, 3, False, 0.0)
    assert p.question["content"] == CONTENTS[0] and p.question["kind"] == "BASE"
    assert p.display_name == "owner/repo"
    assert repo.list_interviews(db, pid)[0]["status"] == "IN_PROGRESS"


def test_start_interview_requires_completed_analysis(tmp_path):
    path = tmp_path / "fail.db"
    pid = seed(path, ok=False)
    db = Database(path)
    with pytest.raises(AnalysisNotReadyError):
        start_interview(db, AIService(MockProvider()), pid, InterviewSettings("COMPREHENSIVE", "NORMAL", 3))
    assert repo.list_interviews(db) == []
    db.dispose()


def test_failed_plan_creates_no_interview(setup):
    db, pid = setup
    ai = AIService(MockProvider({"question_generation": ["not json"]}))
    with pytest.raises(AIResponseFormatError):
        start_interview(db, ai, pid, InterviewSettings("COMPREHENSIVE", "NORMAL", 3))
    assert repo.list_interviews(db) == []


def test_progress_survives_restart(tmp_path):
    path = tmp_path / "restart.db"
    pid = seed(path)
    db = Database(path)
    iid = start_interview(db, AIService(MockProvider({"question_generation": [plan_json(db, pid, 5)]})), pid,
                          InterviewSettings("COMPREHENSIVE", "EASY", 5))
    db.dispose()
    db2 = Database(path)  # 재실행
    p = get_progress(db2, iid)
    assert (p.current_no, p.total, p.status) == (1, 5, "IN_PROGRESS")
    db2.dispose()


def test_call_limit():
    assert [call_limit(n) for n in (3, 5, 10, 15)] == [12, 16, 26, 36]
