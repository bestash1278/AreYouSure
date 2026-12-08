"""AI_PROVIDER=mock 데모 응답: 키 없이 분석 → 질문 → 꼬리질문 → 답변 평가 → 총평이 형식·근거 검증을 통과하는지."""
from config import Settings
from schemas.evaluation_schema import AnswerEvaluationResult, FinalEvaluationResult
from services import code_analyzer as ca
from services.ai_service import AIService, CallBudget, create_provider
from services.code_retriever import RetrieverIndex
from services.project_service import analyze_project
from services.providers.demo_provider import DEMO_NOTE, DemoProvider, parse_chunks
from services.providers.mock_provider import MockProvider
from services.question_service import InterviewSettings, decide_follow_up, plan_base_questions
from tests.test_analysis import GRADLE, JAVA, PY, collected, collection
from utils.validator import EvidenceSnapshot, verify

FILES = [collected("backend/build.gradle", GRADLE, "config"), collected("src/UserService.java", JAVA, "java"),
         collected("app/store.py", PY, "python")]


def _service():
    return AIService(DemoProvider(), prompt_version="v1.1")


def test_mock_setting_uses_demo_provider():
    p = create_provider(Settings(ai_provider="mock"))
    assert isinstance(p, DemoProvider) and isinstance(p, MockProvider)


def test_scripted_responses_still_win():
    p = DemoProvider({"project_analysis": ['{"x": 1}']})
    assert p.generate_json("", "[prompt:project_analysis]\n", {}).text == '{"x": 1}'


def test_parse_chunks_reads_rendered_lines():
    docs = ca.build_docs(FILES)
    chunks = ca.split_chunks(docs[1])
    parsed = parse_chunks(ca.render_chunks(chunks))
    assert [c.chunk_id for c in parsed] == [c.chunk_id for c in chunks]
    assert parsed[0].lines[parsed[0].start] == chunks[0].text.split("\n")[0]


def test_demo_analysis_passes_evidence_check():
    out = analyze_project(collection(FILES), _service(), budget=CallBudget(5))
    names = [t.name for t in out.tech_stack]
    assert "Spring Boot" in names and "Java" in names
    assert out.features and all(f.evidence and not f.invalid for f in out.features + out.tech_stack)
    assert out.evidence_stats.get("OK", 0) > 0 and set(out.evidence_stats) == {"OK"}  # 모든 근거가 실제 코드와 일치
    assert DEMO_NOTE in out.summary


def _analysis_dict(out):
    def items(xs):
        return [{"name": x.name, "evidence": [e.model_dump() for e in x.evidence]} for x in xs]
    return {"summary": out.summary, "tech_stack": items(out.tech_stack), "features": items(out.features)}


def test_demo_questions_follow_up_and_evaluation_flow():
    ai = _service()
    budget = CallBudget(20)
    out = analyze_project(collection(FILES), ai, budget=budget)
    docs = out.docs
    for itype in ("SOURCE_CODE", "COMPREHENSIVE"):
        plan = plan_base_questions(docs, _analysis_dict(out), InterviewSettings(itype, "NORMAL", 3), ai, budget=budget)
        assert len(plan.questions) == 3
        assert len({q["content"] for q in plan.questions}) == 3
    q = plan.questions[0]
    chunks = [c for d in docs for c in ca.split_chunks(d)]
    index = RetrieverIndex(chunks)
    question = {"content": q["content"], "intent": q["intent"], "category": q["category"],
                "target_chunks": q["target_chunk_ids"], "expected_points": q["expected_points"]}
    short = "userRepository로 사용자를 찾고 비밀번호를 확인합니다."
    dec = decide_follow_up(question, short, [question], 2, "NORMAL", index, ai, budget=budget)
    assert dec.need_follow_up and dec.skipped is None and dec.question["content"] != q["content"]
    long = short * 6
    dec2 = decide_follow_up(question, long, [question], 2, "NORMAL", index, ai, budget=budget)
    assert not dec2.need_follow_up

    # 답변 평가: 판정·점수 범위와 근거 검증
    provided = chunks[:3]
    variables = {"difficulty_label": "보통", "question_kind": "기본 질문", "parent_context": "없음",
                 "question": q["content"], "question_intent": q["intent"], "expected_points": q["expected_points"],
                 "answer": "login은 userRepository.findByEmail로 사용자를 찾고 passwordEncoder로 비밀번호를 비교한 뒤 "
                           "맞지 않으면 InvalidPasswordException을 던집니다. 사용자가 없으면 UserNotFoundException입니다.",
                 "code_chunks": ca.render_chunks(provided)}
    res = ai.run("answer_evaluation", variables, AnswerEvaluationResult, budget=budget).data
    assert res.verdict in ("MATCH", "PARTIAL") and res.evidence
    snap = EvidenceSnapshot(docs, provided)
    assert all(verify(e, snap).valid for e in res.evidence)
    res2 = ai.run("answer_evaluation", {**variables, "answer": "잘 모르겠습니다."}, AnswerEvaluationResult).data
    assert res2.verdict == "MISMATCH"

    final = ai.run("final_evaluation", {
        "interview_type_label": "소스코드 이해도", "difficulty_label": "보통", "score_summary": "종합 점수: 70점",
        "question_results": "[]",
        "allowed_review_locations": [{"file_path": "src/UserService.java", "start_line": 15, "end_line": 20}],
    }, FinalEvaluationResult).data
    assert DEMO_NOTE in final.overall_feedback
    assert final.weak_topics[0].review_locations[0].file_path == "src/UserService.java"


def _app_texts(monkeypatch, tmp_path, provider):
    import pytest
    pytest.importorskip("streamlit")
    pytest.importorskip("sqlalchemy")
    from streamlit.testing.v1 import AppTest
    from tests.test_ui_pages import ROOT, TIMEOUT
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "demo.db"))
    monkeypatch.setenv("AI_PROVIDER", provider)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=TIMEOUT).run()
    assert not at.exception
    return [w.value for w in at.warning] + [w.value for w in at.sidebar.warning]


def test_demo_banner_shown_only_in_mock_mode(monkeypatch, tmp_path):
    shown = _app_texts(monkeypatch, tmp_path, "mock")
    assert any("데모 모드로 실행 중입니다" in t for t in shown)
    assert any("데모 모드 (예시 응답)" in t for t in shown)
    hidden = _app_texts(monkeypatch, tmp_path, "gemini")
    assert not any("데모 모드" in t for t in hidden)
