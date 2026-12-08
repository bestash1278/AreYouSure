"""8단계 7번: S01 메인·S02 등록·S03 분석 결과 화면 (Streamlit AppTest, 외부 API 없음).

Streamlit이 설치된 환경(사용자 PC 가상환경)에서 실행된다. DB는 테스트마다 임시 파일을 쓴다.
"""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
pytest.importorskip("sqlalchemy")
from streamlit.testing.v1 import AppTest  # noqa: E402

from config import Settings  # noqa: E402
from database import repository as repo  # noqa: E402
from database.connection import Database  # noqa: E402
from services.github_service import GitHubClient  # noqa: E402
from services.project_service import register_and_analyze  # noqa: E402
from tests.fakes import FakeSession, repo_routes  # noqa: E402
from tests.test_database import FILES, ai, analysis_json  # noqa: E402

TIMEOUT = 30
# AppTest는 상대 경로를 "호출한 파일(tests/)" 기준으로 찾으므로 프로젝트 루트 기준 절대 경로를 쓴다.
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "ui.db"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.setenv("AI_PROVIDER", "mock")
    return path


def seed(path, ok=True) -> int:
    db = Database(path)
    client = GitHubClient(session=FakeSession(repo_routes(FILES)), sleep=lambda s: None)
    svc, _ = ai(analysis_json()) if ok else ai("not json", "not json")
    try:
        register_and_analyze("https://github.com/owner/repo", Settings(ai_provider="mock", github_token="t"), db, svc, client)
    except Exception:  # noqa: BLE001 — 실패 사례 준비
        pass
    pid = repo.list_projects(db)[0]["project_id"]
    db.dispose()
    return pid


def texts(at) -> str:
    parts = []
    for kind in ("title", "markdown", "info", "warning", "error", "caption", "text"):
        parts += [getattr(e, "value", "") or "" for e in getattr(at, kind)]
    return "\n".join(str(p) for p in parts)


def page(name):
    return AppTest.from_file(str(ROOT / "pages" / f"{name}.py"), default_timeout=TIMEOUT)


def test_app_entry_runs(db_path):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=TIMEOUT).run()
    assert not at.exception
    assert "내 프로젝트를 코드로 설명해 보세요" in texts(at)  # 기본 페이지 = 메인


def test_main_empty_state(db_path):
    at = page("main").run()
    assert not at.exception
    assert "아직 등록한 프로젝트가 없습니다" in texts(at)
    assert "아직 진행한 면접이 없습니다" in texts(at)


def test_main_lists_project(db_path):
    seed(db_path)
    at = page("main").run()
    assert not at.exception
    body = texts(at)
    assert "owner/repo" in body and "분석 완료" in body
    assert not at.button(key="start_1").disabled  # 분석 완료 프로젝트는 면접 시작 가능(8번에서 활성화)


def test_main_start_disabled_when_analysis_failed(db_path):
    seed(db_path, ok=False)
    at = page("main").run()
    assert not at.exception
    assert at.button(key="start_1").disabled  # 분석 미완료 프로젝트는 면접 시작 불가


def test_register_button_disabled_until_url(db_path):
    at = page("register").run()
    assert at.button(key="register_btn").disabled


def test_register_invalid_url_no_network(db_path):
    at = page("register").run()
    at.text_input(key="repo_url").input("https://gitlab.com/owner/repo").run()
    at.button(key="register_btn").click().run()
    assert not at.exception
    assert "올바른 GitHub 저장소 주소가 아닙니다" in texts(at)


def test_register_duplicate_shows_warning(db_path):
    seed(db_path)
    at = page("register").run()
    at.text_input(key="repo_url").input("https://github.com/OWNER/repo").run()
    at.button(key="register_btn").click().run()
    assert not at.exception
    assert "이미 등록된 저장소입니다" in texts(at)
    assert at.session_state["busy"] is False


def test_analysis_requires_project(db_path):
    at = page("analysis").run()
    assert not at.exception
    assert "분석 결과를 볼 프로젝트를 선택해 주세요" in texts(at)


def test_analysis_completed_renders_tabs(db_path):
    pid = seed(db_path)
    at = page("analysis")
    at.session_state["current_project_id"] = pid
    at.run()
    assert not at.exception
    assert len(at.tabs) == 6
    body = texts(at)
    assert "owner/repo" in body and "분석 완료" in body and "Spring Boot" in body
    assert "판단 보류" in body  # 근거가 확인되지 않은 기능
    assert any("id 'org.springframework.boot' version '3.5.0'" in c.value for c in at.code)  # 실제 코드 줄 표시
    assert not at.button(key="start_interview").disabled  # 분석 완료 → 면접 시작 가능


def test_analysis_failed_offers_retry(db_path):
    pid = seed(db_path, ok=False)
    at = page("analysis")
    at.session_state["current_project_id"] = pid
    at.run()
    assert not at.exception
    assert "분석에 실패했습니다" in texts(at)
    assert at.button(key="retry_analysis") is not None
    assert at.button(key="start_interview").disabled  # 분석 실패 → 면접 시작 불가


# ---------- 8단계 8·9번: 면접 설정·진행 ----------
def test_setup_requires_project(db_path):
    at = page("interview_setup").run()
    assert not at.exception
    assert "면접을 진행할 프로젝트를 선택해 주세요" in texts(at)


def test_setup_renders_options(db_path):
    pid = seed(db_path)
    at = page("interview_setup")
    at.session_state["current_project_id"] = pid
    at.run()
    assert not at.exception
    assert at.radio(key="setup_type").value == "COMPREHENSIVE"
    assert at.radio(key="setup_difficulty").value == "NORMAL"
    assert at.selectbox(key="setup_total").value == 5
    assert at.toggle(key="setup_follow_up").value is True
    assert "꼬리질문 포함 전체 5문항" in texts(at)
    at.selectbox(key="setup_total").select(10).run()
    assert "꼬리질문 포함 전체 10문항" in texts(at)


def test_setup_blocks_failed_analysis(db_path):
    pid = seed(db_path, ok=False)
    at = page("interview_setup")
    at.session_state["current_project_id"] = pid
    at.run()
    assert not at.exception
    assert "분석이 완료된 프로젝트만 면접을 시작할 수 있습니다" in texts(at)


def test_run_page_shows_current_question(db_path):
    from services.ai_service import AIService
    from services.interview_service import start_interview
    from services.providers.mock_provider import MockProvider
    from services.question_service import InterviewSettings
    from tests.test_interview_service import CONTENTS, plan_json

    pid = seed(db_path)
    db = Database(db_path)
    iid = start_interview(db, AIService(MockProvider({"question_generation": [plan_json(db, pid, 3, "SOURCE_CODE")]})),
                          pid, InterviewSettings("SOURCE_CODE", "HARD", 3))
    db.dispose()
    at = page("interview_run")
    at.query_params["interview_id"] = str(iid)  # 새로고침 시 URL로 복원되는 경로
    at.run()
    assert not at.exception
    body = texts(at)
    assert "문항 1 / 3" in body and CONTENTS[0] in body and "소스코드 이해도" in body and "어려움" in body
    assert "기본 질문" in body
    assert "판정" not in body and "점수" not in body  # 면접 중 평가 비공개


# ---------- 8단계 10번: 답변 제출·진행률·중복 클릭 ----------
def app_page(name, iid):
    """app.py의 내비게이션을 거쳐 페이지를 연다(페이지 간 이동 switch_page가 동작하는 환경)."""
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=TIMEOUT)
    at.query_params["interview_id"] = str(iid)
    at.switch_page(f"pages/{name}.py").run()
    return at


def _start_run_page(db_path, n=3):
    from services.ai_service import AIService
    from services.interview_service import start_interview
    from services.providers.mock_provider import MockProvider
    from services.question_service import InterviewSettings
    from tests.test_interview_service import plan_json

    pid = seed(db_path)
    db = Database(db_path)
    iid = start_interview(db, AIService(MockProvider({"question_generation": [plan_json(db, pid, n, "SOURCE_CODE")]})),
                          pid, InterviewSettings("SOURCE_CODE", "NORMAL", n, False))  # 꼬리질문 없이 기본 질문만
    db.dispose()
    at = app_page("interview_run", iid)
    return at, iid, db_path


def test_run_page_rejects_empty_answer(db_path):
    at, iid, _ = _start_run_page(db_path)
    assert not at.exception and not at.button(key="submit_answer").disabled
    at.button(key="submit_answer").click().run()
    assert not at.exception
    assert "답변을 입력해 주세요" in texts(at)
    assert "문항 1 / 3" in texts(at)  # 진행 없음
    at.text_area(key=f"answer_{_current_qid(db_path, iid)}").input("   ").run()
    at.button(key="submit_answer").click().run()
    assert "답변을 입력해 주세요" in texts(at) and "문항 1 / 3" in texts(at)


def _current_qid(db_path, iid):
    from services.interview_service import get_progress
    db = Database(db_path)
    try:
        return get_progress(db, iid).question["id"]
    finally:
        db.dispose()


def test_run_page_submit_advances_progress(db_path):
    from tests.test_interview_service import CONTENTS
    at, iid, _ = _start_run_page(db_path)
    qid = _current_qid(db_path, iid)
    at.text_area(key=f"answer_{qid}").input("login은 사용자가 없으면 예외를 던집니다.").run()
    at.button(key="submit_answer").click().run()
    assert not at.exception
    body = texts(at)
    assert "문항 2 / 3" in body and CONTENTS[1] in body
    assert at.session_state["busy"] is False
    assert at.text_area(key=f"answer_{_current_qid(db_path, iid)}").value == ""  # 새 문항은 빈 입력
    assert "판정" not in body and "점수" not in body and "꼬리질문 판단" not in body


def test_run_page_double_click_saves_once(db_path):
    from database import repository as repo
    at, iid, _ = _start_run_page(db_path)
    qid = _current_qid(db_path, iid)
    at.text_area(key=f"answer_{qid}").input("첫 답변").run()
    at.button(key="submit_answer").click().run()
    # 이전 화면에서 같은 문항을 다시 제출하는 상황(두 번 클릭·뒤로가기 재제출)을 서비스 호출로 재현
    from services.ai_service import AIService
    from services.interview_service import submit_answer
    from services.providers.mock_provider import MockProvider
    db = Database(db_path)
    p = submit_answer(db, AIService(MockProvider()), iid, qid, "두 번째 제출", at.session_state[f"token_{qid}"])
    answers = [q.answer for q in repo.get_interview_detail(db, iid).questions if q.answer]
    db.dispose()
    assert len(answers) == 1 and answers[0].content == "첫 답변" and p.current_no == 2


def test_run_page_retry_after_ai_failure(db_path):
    """다음 문항 결정 실패 시 답변은 보존되고 [다시 시도]만 노출된다."""
    from services.ai_service import AIService
    from services.interview_service import start_interview
    from services.providers.mock_provider import MockProvider
    from services.question_service import InterviewSettings
    from tests.test_interview_service import plan_json

    pid = seed(db_path)
    db = Database(db_path)
    iid = start_interview(db, AIService(MockProvider({"question_generation": [plan_json(db, pid, 3, "SOURCE_CODE")]})),
                          pid, InterviewSettings("SOURCE_CODE", "NORMAL", 3, True))
    from database import repository as repo
    qid = repo.get_interview_detail(db, iid).questions[0].id
    repo.save_answer(db, qid, "저장된 답변", "pre-token")  # 답변은 저장됐지만 다음 문항이 없는 상태
    db.dispose()
    at = page("interview_run")
    at.query_params["interview_id"] = str(iid)
    at.run()
    assert not at.exception
    assert "답변은 저장되었습니다" in texts(at)
    assert not any(b.key == "submit_answer" for b in at.button)
    at.button(key="retry_next").click().run()  # mock 제공자는 빈 응답 → 꼬리질문 없이 다음 기본 질문
    assert not at.exception
    assert "문항 2 / 3" in texts(at)


def _answer_all(at, db_path, iid, n=3):
    for i in range(n):
        qid = _current_qid(db_path, iid)
        at.text_area(key=f"answer_{qid}").input(f"답변 {i}").run()
        at.button(key="submit_answer").click().run()
        assert not at.exception


def test_run_page_last_answer_moves_to_result_with_failed_evaluation(db_path):
    """마지막 문항 제출 후 평가가 자동 시작된다. 모의 제공자는 빈 응답이라 평가 실패 → 결과 화면의 다시 시도 버튼."""
    at, iid, _ = _start_run_page(db_path, n=3)
    _answer_all(at, db_path, iid)
    body = texts(at)
    assert "면접 결과" in body and "평가를 마치지 못한 문항이 있습니다: 1번, 2번, 3번" in body
    assert any(b.key == "retry_eval" for b in at.button) and not any(b.key == "submit_answer" for b in at.button)
    assert at.session_state["busy"] is False
    assert not at.metric  # 실패 상태에서는 점수 미표시


def _eval_provider(db_path, evals, finals=None):
    from services.providers.mock_provider import MockProvider
    from tests.test_evaluation import final_json, real_evidence, target_chunk
    db = Database(db_path)
    ev = real_evidence(target_chunk(db, 1))
    db.dispose()
    responses = {"answer_evaluation": [e(ev) if callable(e) else e for e in evals],
                 "final_evaluation": finals if finals is not None else [final_json(ev)]}
    return MockProvider(responses), ev


def test_result_page_shows_score_chart_and_evidence(db_path, monkeypatch):
    """마지막 문항 제출 → 자동 평가 → S06: 종합 점수·판정 분포·그래프·문항별 근거·취약 기술."""
    from services.ai_service import AIService
    from tests.test_evaluation import eval_json

    at, iid, _ = _start_run_page(db_path, n=3)
    provider, ev = _eval_provider(db_path, [lambda e: eval_json("PARTIAL", evidence=[e])])
    monkeypatch.setattr("ui.context.get_ai", lambda: AIService(provider))
    _answer_all(at, db_path, iid)
    body = texts(at)
    assert "면접 결과" in body and "학습용 피드백이며" in body
    assert [m.value for m in at.metric] == ["78점"]
    assert "부분 일치 3" in body and "일치 0" in body
    assert at.get("plotly_chart")  # 항목별 점수 그래프
    assert "평가 제외 항목: 문제 해결 능력" in body
    assert "전반적으로 기본 흐름은 이해하고 있습니다." in body
    assert "취약 기술 및 복습 파일" in [h.value for h in at.subheader]
    assert at.dataframe  # 취약 기술 표
    assert any(ev["code_excerpt"] in c.value for c in at.code)  # 분석 커밋의 실제 코드 줄 표시
    assert "판단 이유" in body and "부족한 설명" in body
    assert not any(b.key == "retry_eval" for b in at.button)
    assert at.session_state["busy"] is False
    assert sum(1 for c in provider.calls if c["name"] == "answer_evaluation") == 3


def test_result_page_all_undetermined_shows_no_score(db_path, monkeypatch):
    from services.ai_service import AIService
    from tests.test_evaluation import SCORES, eval_json

    at, iid, _ = _start_run_page(db_path, n=3)
    provider, _ = _eval_provider(db_path, [eval_json("UNDETERMINED", scores={k: None for k in SCORES})])
    monkeypatch.setattr("ui.context.get_ai", lambda: AIService(provider))
    _answer_all(at, db_path, iid)
    body = texts(at)
    assert [m.value for m in at.metric] == ["-"] and "평가 가능 항목 없음" in body
    assert "판단 보류 3" in body and not at.get("plotly_chart")
    assert "판단 보류 — 제공된 코드로 확인할 수 없음" in body


def test_result_page_failed_question_retry_then_complete(db_path, monkeypatch):
    from services.ai_service import AIService
    from tests.test_evaluation import eval_json

    at, iid, _ = _start_run_page(db_path, n=3)
    provider, _ = _eval_provider(db_path, ["{}", "{}", lambda e: eval_json("PARTIAL", evidence=[e])])  # 1번 문항만 형식 오류
    monkeypatch.setattr("ui.context.get_ai", lambda: AIService(provider))
    _answer_all(at, db_path, iid)
    assert "평가를 마치지 못한 문항이 있습니다: 1번" in texts(at)
    assert any(b.key == "retry_eval" for b in at.button) and not at.metric
    res = app_page("result", iid)  # 결과 화면을 다시 열어(조회 모드) 재시도 버튼을 누른다
    res.button(key="retry_eval").click().run()  # 실패한 1번 문항만 다시 평가
    assert not res.exception
    assert [m.value for m in res.metric] == ["78점"] and not any(b.key == "retry_eval" for b in res.button)
    assert sum(1 for c in provider.calls if c["name"] == "answer_evaluation") == 5  # 1번 2회 실패 + 2·3번 + 재시도 1


def test_result_page_final_feedback_failure_shows_retry(db_path, monkeypatch):
    from services.ai_service import AIService
    from tests.test_evaluation import eval_json

    at, iid, _ = _start_run_page(db_path, n=3)
    provider, _ = _eval_provider(db_path, [lambda e: eval_json("PARTIAL", evidence=[e])], finals=["not json"])
    monkeypatch.setattr("ui.context.get_ai", lambda: AIService(provider))
    _answer_all(at, db_path, iid)
    assert [m.value for m in at.metric] == ["78점"] and "총평 생성 실패" in texts(at)  # 점수·문항 결과는 유지
    assert any(b.key == "retry_feedback" for b in at.button)


def test_result_page_view_mode_makes_no_ai_call(db_path, monkeypatch):
    """저장된 결과를 다시 열면(조회 모드) AI를 호출하지 않는다."""
    from services.ai_service import AIService
    from tests.test_evaluation import eval_json

    at, iid, _ = _start_run_page(db_path, n=3)
    provider, _ = _eval_provider(db_path, [lambda e: eval_json("PARTIAL", evidence=[e])])
    monkeypatch.setattr("ui.context.get_ai", lambda: AIService(provider))
    _answer_all(at, db_path, iid)
    calls = len(provider.calls)
    again = app_page("result", iid)
    assert not again.exception and [m.value for m in again.metric] == ["78점"]
    assert len(provider.calls) == calls


def test_result_page_incomplete_interview_hides_scores(db_path):
    at, iid, _ = _start_run_page(db_path, n=3)
    qid = _current_qid(db_path, iid)
    at.text_area(key=f"answer_{qid}").input("답변").run()
    at.button(key="submit_answer").click().run()
    res = app_page("result", iid)
    body = texts(res)
    assert not res.exception and "미완료 면접입니다. 저장된 질문과 답변만 표시합니다." in body
    assert not res.metric and not res.get("plotly_chart")


def test_result_page_requires_interview(db_path):
    at = page("result").run()
    assert not at.exception and "결과를 볼 면접을 선택해 주세요" in texts(at)
