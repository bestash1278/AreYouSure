"""8단계 14번: 전체 흐름 통합 테스트 (MockProvider·가짜 GitHub 응답, 실제 외부 호출 없음).

등록 → 분석 → 면접 설정 → 답변 → 꼬리질문 → 평가 → 결과 → 기록 조회를 app.py의 실제 화면 코드로 끝까지 실행한다.
화면 사이 상태는 사용자가 새로고침·재진입하는 것과 같이 DB와 URL 파라미터(project_id·interview_id)로만 전달한다.
"""
import pytest

pytest.importorskip("streamlit")
pytest.importorskip("sqlalchemy")
from streamlit.testing.v1 import AppTest  # noqa: E402

from database import repository as repo  # noqa: E402
from database.connection import Database  # noqa: E402
from services.ai_service import AIService  # noqa: E402
from services.github_service import GitHubClient  # noqa: E402
from services.providers.mock_provider import MockProvider  # noqa: E402
from tests.fakes import FakeSession, repo_routes  # noqa: E402
from tests.test_answer_flow import ANSWER, FOLLOW_Q, follow_json  # noqa: E402
from tests.test_database import FILES, analysis_json  # noqa: E402
from tests.test_evaluation import eval_json, final_json, real_evidence, target_chunk  # noqa: E402
from tests.test_interview_service import plan_json  # noqa: E402
from tests.test_ui_pages import ROOT, TIMEOUT, db_path, texts  # noqa: E402,F401


def open_page(name, **params):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=TIMEOUT)
    for k, v in params.items():
        at.query_params[k] = str(v)
    return at.switch_page(f"pages/{name}.py").run()


def test_full_flow_register_to_history(db_path, monkeypatch):
    provider = MockProvider({"project_analysis": [analysis_json()]})
    ai = AIService(provider)
    monkeypatch.setattr("ui.context.get_ai", lambda: ai)
    real_client = GitHubClient
    monkeypatch.setattr("services.project_service.GitHubClient",
                        lambda **kw: real_client(session=FakeSession(repo_routes(FILES)), sleep=lambda s: None))

    # 1) 등록 → 분석 (S02 → S03 자동 이동)
    at = open_page("register")
    at.text_input(key="repo_url").input("https://github.com/owner/repo").run()
    at.button(key="register_btn").click().run()
    assert not at.exception
    body = texts(at)
    assert "owner/repo" in body and "분석 완료" in body and "Spring Boot" in body
    assert not at.button(key="start_interview").disabled
    db = Database(db_path)
    pid = repo.list_projects(db)[0]["project_id"]
    ev = real_evidence(target_chunk(db, pid))
    provider.add("question_generation", plan_json(db, pid, 3))
    provider.add("follow_up_question", follow_json(db, pid), follow_json(db, pid, need=False))
    provider.add("answer_evaluation", eval_json("PARTIAL", evidence=[ev]))
    provider.add("final_evaluation", final_json(ev))
    db.dispose()

    # 2) 면접 설정 → 시작 (S04 → S05)
    at = open_page("interview_setup", project_id=pid)
    at.selectbox(key="setup_total").select(3).run()
    at.button(key="start_btn").click().run()
    assert not at.exception and "문항 1 / 3" in texts(at)
    db = Database(db_path)
    iid = repo.list_interviews(db)[0]["interview_id"]
    db.dispose()

    # 3) 답변 → 꼬리질문 → 답변 → 기본 질문 → 답변 → 자동 평가 → 결과 (S05 → S06)
    at = open_page("interview_run", interview_id=iid)
    qid = at.text_area[0].key.split("_")[1]
    at.text_area(key=f"answer_{qid}").input(ANSWER).run()
    at.button(key="submit_answer").click().run()
    body = texts(at)
    assert not at.exception and "문항 2 / 3" in body and FOLLOW_Q in body and "꼬리질문" in body
    assert "판정" not in body and "점수" not in body  # 면접 중 평가 비공개
    for text in ("예외는 컨트롤러 어드바이스에서 처리합니다.", "logout은 세션 저장소에서 사용자를 제거합니다."):
        qid = at.text_area[0].key.split("_")[1]
        at.text_area(key=f"answer_{qid}").input(text).run()
        at.button(key="submit_answer").click().run()
        assert not at.exception
    body = texts(at)
    assert "면접 결과" in body and [m.value for m in at.metric] == ["78점"]
    assert at.get("plotly_chart") and any(ev["code_excerpt"] in c.value for c in at.code)
    assert "전반적으로 기본 흐름은 이해하고 있습니다." in body

    db = Database(db_path)
    iv = repo.get_interview_detail(db, iid)
    assert iv.status == "COMPLETED" and iv.total_score == 78
    assert [(q.kind, q.status) for q in iv.questions if q.status == "ASKED"] == [("BASE", "ASKED"), ("BASE", "ASKED"), ("FOLLOW_UP", "ASKED")]
    assert sum(q.status == "DROPPED" for q in iv.questions) == 1  # 꼬리질문이 들어가 기본 후보 1개 제외, 전체는 3문항
    assert iv.ai_call_count <= 2 * 3 + 6
    db.dispose()
    calls = len(provider.calls)

    # 4) 기록 조회 (S07 → S06 조회 모드): AI를 다시 호출하지 않는다
    at = open_page("history")
    assert not at.exception and "78" in texts(at) and "완료" in texts(at)
    at.button(key=f"view_iv_{iid}").click().run()
    assert not at.exception and [m.value for m in at.metric] == ["78점"]
    assert len(provider.calls) == calls

    # 5) 메인의 최근 기록에서도 같은 결과로 이동
    at = open_page("main")
    at.button(key=f"recent_{iid}").click().run()
    assert not at.exception and [m.value for m in at.metric] == ["78점"]
