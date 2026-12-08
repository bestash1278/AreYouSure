"""8단계 13번: 면접 기록 S07과 결과 S06 조회 모드 (실제 API 없음)."""
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")
pytest.importorskip("sqlalchemy")

from database import repository as repo  # noqa: E402
from database.connection import Database  # noqa: E402
from tests.test_ui_pages import app_page, db_path, page, seed, texts  # noqa: E402,F401


def plan(n=3):
    return [{"plan_no": i + 1, "category": "SOURCE_CODE", "content": f"질문 {i + 1} 입니다. 코드를 설명해 주세요.",
             "normalized_text": f"질문 {i + 1}"} for i in range(n)]


def add_interview(db, analysis_id, status="COMPLETED", score=71, answered=True):
    iid = repo.create_interview(db, analysis_id, "COMPREHENSIVE", "NORMAL", 3, True, plan())
    if answered:
        q = repo.get_interview_detail(db, iid).questions[0]
        repo.save_answer(db, q.id, "저장된 답변 내용", f"tok-{iid}")
    if status != "IN_PROGRESS":
        repo.set_interview_status(db, iid, status)
    if status == "COMPLETED":
        repo.save_interview_result(db, iid, score, {"code_understanding": 70.0, "technical_accuracy": None,
                                                    "specificity": None, "problem_solving": None, "logic": None},
                                   {"MATCH": 0, "PARTIAL": 1, "MISMATCH": 0, "UNDETERMINED": 0}, None)
    return iid


def add_project(db, full_name):
    owner, name = full_name.split("/")
    repo_info = SimpleNamespace(full_name=full_name, owner=owner, repo=name, default_branch="main", description="")
    _, aid = repo.create_project_with_analysis(db, repo_info, SimpleNamespace(sha="b" * 40, branch="main"))
    return aid


def metric_values(at):
    return [m.value for m in at.metric]


def test_history_empty(db_path):
    at = page("history").run()
    assert not at.exception and "아직 진행한 면접이 없습니다" in texts(at)


def test_history_lists_status_and_score_and_filters(db_path):
    pid = seed(db_path)
    db = Database(db_path)
    a1 = repo.latest_analysis_id(db, pid)
    done = add_interview(db, a1, "COMPLETED", 71)
    add_interview(db, a1, "IN_PROGRESS")
    add_interview(db, a1, "EVALUATION_FAILED")
    a2 = add_project(db, "other/repo2")
    b_done = add_interview(db, a2, "COMPLETED", 88)
    empty_pid = repo.list_projects(db)
    db.dispose()

    at = page("history").run()
    assert not at.exception
    body = texts(at)
    for label in ("완료", "미완료", "평가 실패", "owner/repo", "other/repo2"):
        assert label in body
    assert "71" in body and "88" in body
    assert len([b for b in at.button if b.key and b.key.startswith("view_iv_")]) == 4

    ids = {p["display_name"]: p["project_id"] for p in empty_pid}
    at.selectbox(key="history_project").select(ids["other/repo2"]).run()  # 프로젝트 필터
    keys = [b.key for b in at.button if b.key and b.key.startswith("view_iv_")]
    assert keys == [f"view_iv_{b_done}"] and "owner/repo" not in texts(at).replace("other/repo2", "")
    assert done not in [int(k.rsplit("_", 1)[1]) for k in keys]


def test_history_filter_without_records(db_path):
    seed(db_path)
    db = Database(db_path)
    a2 = add_project(db, "other/empty")
    add_interview(db, repo.latest_analysis_id(db, 1))
    pid2 = [p for p in repo.list_projects(db) if p["display_name"] == "other/empty"][0]["project_id"]
    db.dispose()
    at = page("history").run()
    at.selectbox(key="history_project").select(pid2).run()
    assert "선택한 프로젝트의 면접 기록이 없습니다" in texts(at)


def test_history_survives_restart(db_path):
    pid = seed(db_path)
    db = Database(db_path)
    iid = add_interview(db, repo.latest_analysis_id(db, pid), "COMPLETED", 64)
    before = repo.list_interviews(db)
    db.dispose()
    db2 = Database(db_path)  # 앱 재실행: 같은 파일을 새로 연다
    assert repo.list_interviews(db2) == before
    assert repo.get_interview_detail(db2, iid).total_score == 64
    db2.dispose()
    at = page("history").run()
    assert "64" in texts(at) and any(b.key == f"view_iv_{iid}" for b in at.button)


def test_history_view_button_opens_result_without_ai(db_path, monkeypatch):
    """[보기] → S06 조회 모드. AI·GitHub는 호출하지 않는다(호출하면 실패하는 가짜로 대체)."""
    pid = seed(db_path)
    db = Database(db_path)
    iid = add_interview(db, repo.latest_analysis_id(db, pid), "COMPLETED", 71)
    db.dispose()
    def boom(*a, **k):
        raise AssertionError("조회 모드에서 외부 호출 발생")
    monkeypatch.setattr("ui.context.get_ai", boom)
    monkeypatch.setattr("services.github_service.GitHubClient.__init__", boom)
    monkeypatch.setattr("services.ai_service.AIService.run", boom)

    at = app_page("history", iid)
    at.button(key=f"view_iv_{iid}").click().run()
    assert not at.exception
    body = texts(at)
    assert "면접 결과" in body and metric_values(at) == ["71점"] and "학습용 피드백이며" in body
    assert not any(b.key in ("retry_eval", "retry_feedback") for b in at.button)


def test_result_view_incomplete_interview_shows_questions_only(db_path):
    pid = seed(db_path)
    db = Database(db_path)
    iid = add_interview(db, repo.latest_analysis_id(db, pid), "IN_PROGRESS")
    db.dispose()
    at = app_page("result", iid)
    body = texts(at)
    assert not at.exception and "미완료 면접입니다. 저장된 질문과 답변만 표시합니다." in body
    assert not at.metric and "판단 보류" not in body


def test_result_back_to_history_filters_by_project(db_path):
    pid = seed(db_path)
    db = Database(db_path)
    iid = add_interview(db, repo.latest_analysis_id(db, pid), "COMPLETED", 71)
    db.dispose()
    at = app_page("result", iid)
    at.button(key="to_history").click().run()
    assert not at.exception and "면접 기록" in [t.value for t in at.title]
    assert at.selectbox(key="history_project").value == pid


def test_main_recent_records_link_to_result(db_path):
    pid = seed(db_path)
    db = Database(db_path)
    iid = add_interview(db, repo.latest_analysis_id(db, pid), "COMPLETED", 71)
    db.dispose()
    at = page("main").run()
    body = texts(at)
    assert not at.exception and "71" in body and "완료" in body and "종합 면접" in body
    assert any(b.key == f"recent_{iid}" for b in at.button) and any(b.key == "all_history" for b in at.button)
