"""8단계 6번: SQLite/SQLAlchemy 모델 제약, 등록·분석 저장, 재분석, 재실행 후 조회.

SQLAlchemy가 설치된 환경(사용자 PC 가상환경)에서 실행된다. 외부 API는 모의 응답을 쓴다.
"""
import json

import pytest

sqlalchemy = pytest.importorskip("sqlalchemy")
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from config import Settings  # noqa: E402
from database import repository as repo  # noqa: E402
from database.connection import Database  # noqa: E402
from database.models import Analysis, Answer, Evaluation, Interview, Project, Question, SourceFile  # noqa: E402
from services.ai_service import AIService  # noqa: E402
from services.github_service import GitHubClient  # noqa: E402
from services.project_service import register_and_analyze, retry_analysis  # noqa: E402
from services.providers.mock_provider import MockProvider  # noqa: E402
from tests.fakes import FakeSession, repo_routes  # noqa: E402
from tests.test_analysis import GRADLE, JAVA  # noqa: E402
from utils.errors import AIResponseFormatError, DuplicateProjectError  # noqa: E402

URL = "https://github.com/owner/repo"
FILES = {
    "backend/build.gradle": GRADLE,
    "src/UserService.java": JAVA,
    "src/main/resources/application.yml": "spring:\n  datasource:\n    password: realPass123",  # 민감정보 → 제외
    "logo.png": b"\x89PNG\x00",
}


def analysis_json():
    tech_ev = {"chunk_id": "1:1-9", "file_path": "backend/build.gradle", "start_line": 2, "end_line": 2,
               "code_excerpt": "id 'org.springframework.boot' version '3.5.0'", "explanation": "플러그인"}
    fake_ev = {"chunk_id": "7:1-2", "file_path": "src/Nope.java", "start_line": 1, "end_line": 1,
               "code_excerpt": "x", "explanation": "지어낸 근거"}
    return json.dumps({
        "summary": "Spring Boot 서비스",
        "tech_stack": [{"name": "Spring Boot", "category": "FRAMEWORK", "confidence": "HIGH", "evidence": [tech_ev]}],
        "features": [{"name": "로그인", "description": "d", "evidence": [fake_ev]}],
        "file_roles": [{"file_path": "src/UserService.java", "role": "회원 로직", "key_symbols": ["login"]}],
        "unanalyzed_notes": [],
    }, ensure_ascii=False)


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "app.db")
    yield d
    d.dispose()


def github():
    session = FakeSession(repo_routes(FILES))
    return GitHubClient(session=session, sleep=lambda s: None), session


def ai(*texts):
    provider = MockProvider({"project_analysis": list(texts)})
    return AIService(provider), provider


SETTINGS = Settings(ai_provider="mock", github_token="t")


# ---------- 등록·분석·조회 ----------
def test_register_and_analyze_saves_everything(db):
    client, _ = github()
    svc, _ = ai(analysis_json())
    steps = []
    analysis_id = register_and_analyze(URL, SETTINGS, db, svc, client, on_step=lambda s, m: steps.append(s))
    a = repo.get_analysis(db, analysis_id)
    assert a["status"] == "COMPLETED" and a["full_name"] == "owner/repo" and len(a["commit_sha"]) == 40
    assert [(t["name"], t["status"]) for t in a["tech_stack"]] == [("Spring Boot", "확인")]
    feat = a["features"][0]
    assert feat["status"] == "판단 보류" and feat["invalid"][0]["reason"] == "NOT_IN_PROVIDED_CHUNK"
    assert {f["path"] for f in a["included_files"]} == {"backend/build.gradle", "src/UserService.java"}
    reasons = {f["path"]: f["reason"] for f in a["excluded_files"]}
    assert reasons == {"src/main/resources/application.yml": "SENSITIVE_CONTENT", "logo.png": "BINARY"}
    role = next(f for f in a["included_files"] if f["path"] == "src/UserService.java")["role"]
    assert role == "회원 로직"
    assert a["limitations"]["evidence_stats"] == {"OK": 1, "NOT_IN_PROVIDED_CHUNK": 1}
    assert "수집 결과 저장" in steps and "AI 분석" in steps
    projects = repo.list_projects(db)
    assert len(projects) == 1 and projects[0]["status"] == "COMPLETED"


def test_secret_content_not_stored(db):
    client, _ = github()
    svc, _ = ai(analysis_json())
    analysis_id = register_and_analyze(URL, SETTINGS, db, svc, client)
    with db.session() as s:
        rows = s.scalars(select(SourceFile).where(SourceFile.analysis_id == analysis_id)).all()
        contents = [f.content for f in rows if f.content]
    assert contents and not any("realPass123" in c for c in contents)


def test_duplicate_registration_makes_no_github_call(db):
    client, _ = github()
    svc, _ = ai(analysis_json())
    register_and_analyze(URL, SETTINGS, db, svc, client)
    client2, session2 = github()
    with pytest.raises(DuplicateProjectError) as exc:
        register_and_analyze("https://github.com/OWNER/repo.git", SETTINGS, db, svc, client2)
    assert exc.value.project_id is not None and session2.calls == []


def test_ai_failure_keeps_files_and_retry_without_github(db):
    client, session = github()
    bad, _ = ai("not json", '{"summary": 1}')
    with pytest.raises(AIResponseFormatError):
        register_and_analyze(URL, SETTINGS, db, bad, client)
    [p] = repo.list_projects(db)
    assert p["status"] == "FAILED" and p["error_code"] == "M-AI-02"
    calls_before = len(session.calls)
    good, provider = ai(analysis_json())
    retry_analysis(p["analysis_id"], db, good)
    a = repo.get_analysis(db, p["analysis_id"])
    assert a["status"] == "COMPLETED" and a["error_code"] is None
    assert len(session.calls) == calls_before  # GitHub 재요청 없음
    assert "[chunk_id: 2:" in provider.calls[0]["user"]  # 저장된 파일로 같은 조각 번호 재구성


def test_data_persists_across_restart(tmp_path):
    path = tmp_path / "persist.db"
    d1 = Database(path)
    client, _ = github()
    svc, _ = ai(analysis_json())
    analysis_id = register_and_analyze(URL, SETTINGS, d1, svc, client)
    d1.dispose()
    d2 = Database(path)  # 프로그램 재실행
    assert repo.get_analysis(d2, analysis_id)["status"] == "COMPLETED"
    assert repo.list_projects(d2)[0]["full_name"] == "owner/repo"
    d2.dispose()


def test_recover_stale_states(db):
    with db.session() as s:
        p = Project(github_url="u", owner="o", repo_name="r", full_name="o/r", default_branch="main")
        a = Analysis(project=p, commit_sha="a" * 40, branch="main", status="RUNNING")
        iv = Interview(analysis=a, interview_type="COMPREHENSIVE", difficulty="NORMAL", total_questions=5, status="EVALUATING")
        s.add_all([p, a, iv])
    assert repo.recover_stale_states(db) == {"analysis_failed": 1, "interview_evaluation_failed": 1}
    with db.session() as s:
        assert s.scalars(select(Analysis)).one().status == "FAILED"
        assert s.scalars(select(Interview)).one().status == "EVALUATION_FAILED"


# ---------- 제약조건 (07 문서) ----------
@pytest.fixture
def seeded(db):
    with db.session() as s:
        p = Project(github_url="u", owner="o", repo_name="r", full_name="o/r", default_branch="main")
        a = Analysis(project=p, commit_sha="a" * 40, branch="main", status="COMPLETED")
        s.add_all([p, a])
        s.flush()
        aid = a.id
    iid = repo.create_interview(db, aid, "COMPREHENSIVE", "NORMAL", 5, True, [
        {"plan_no": 1, "category": "SOURCE_CODE", "content": "질문1", "normalized_text": "질문1"},
        {"plan_no": 2, "category": "TECH_STACK", "content": "질문2", "normalized_text": "질문2"},
    ])
    return db, aid, iid


def _expect_integrity(db, obj_factory):
    with pytest.raises(IntegrityError):
        with db.session() as s:
            s.add(obj_factory(s))
            s.flush()


def test_interview_created_with_first_question_asked(seeded):
    db, _, iid = seeded
    iv = repo.get_interview_detail(db, iid)
    assert [(q.status, q.order_no) for q in iv.questions] == [("ASKED", 1), ("PLANNED", None)]
    assert repo.list_interviews(db)[0]["interview_id"] == iid


def test_answer_idempotent(seeded):
    db, _, iid = seeded
    qid = repo.get_interview_detail(db, iid).questions[0].id
    first, created = repo.save_answer(db, qid, "답변", "tok-1")
    again, created2 = repo.save_answer(db, qid, "다른 답변", "tok-2")
    assert created and not created2 and first == again


def test_constraints(seeded):
    db, aid, iid = seeded
    qid = repo.get_interview_detail(db, iid).questions[0].id
    aid_ans, _ = repo.save_answer(db, qid, "답변", "tok-1")
    _expect_integrity(db, lambda s: Project(github_url="u", owner="o", repo_name="r", full_name="o/r", default_branch="m"))
    _expect_integrity(db, lambda s: Interview(analysis_id=aid, interview_type="COMPREHENSIVE", difficulty="NORMAL", total_questions=7))
    _expect_integrity(db, lambda s: SourceFile(analysis_id=aid, path=".env", status="EXCLUDED", exclude_reason="SENSITIVE_PATH", content="SECRET"))
    _expect_integrity(db, lambda s: Evaluation(answer_id=aid_ans, status="DONE", verdict="UNDETERMINED", score_logic=5))
    _expect_integrity(db, lambda s: Evaluation(answer_id=aid_ans, status="DONE", verdict="MATCH", score_code_understanding=36))
    _expect_integrity(db, lambda s: Question(interview_id=iid, kind="FOLLOW_UP", status="PLANNED", category="X", content="q", normalized_text="q"))
    _expect_integrity(db, lambda s: Question(interview_id=iid, kind="BASE", status="ASKED", order_no=1, category="X", content="q", normalized_text="q"))
    _expect_integrity(db, lambda s: Answer(question_id=qid, content="중복", char_count=2, submit_token="tok-x"))
    _expect_integrity(db, lambda s: Interview(analysis_id=9999, interview_type="COMPREHENSIVE", difficulty="NORMAL", total_questions=5))


def test_cascade_delete(seeded):
    db, _, iid = seeded
    qid = repo.get_interview_detail(db, iid).questions[0].id
    repo.save_answer(db, qid, "답변", "tok-1")
    with db.session() as s:
        s.delete(s.scalars(select(Project)).one())
    with db.session() as s:
        counts = [s.scalar(select(func.count()).select_from(m)) for m in (Analysis, Interview, Question, Answer)]
    assert counts == [0, 0, 0, 0]
