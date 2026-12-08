"""면접 종료 후 문항별 답변 검증 (06 문서 5.4절 1~2·6절, 09 문서 4.4절·5.3절).

문항마다: 관련 코드 조각 검색 → answer_evaluation 호출 → 근거를 분석 커밋의 실제 코드와 대조 →
무효 근거 제거, 유효 근거가 없으면 '판단 보류'(점수 null) → 문항 단위로 저장(실패한 문항만 다시 평가 가능).
모든 문항이 끝나면 점수를 코드로 계산하고(services/scoring.py) final_evaluation으로 총평·취약 기술을 만든다.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

from database import repository as repo
from schemas.evaluation_schema import AnswerEvaluationResult, FinalEvaluationResult
from services.ai_service import CallBudget
from services.code_analyzer import build_docs, render_chunks, split_chunks
from services.code_retriever import RetrieverIndex
from services.interview_service import call_limit
from services.project_service import _collection_from_db
from services.question_service import DIFFICULTIES, INTERVIEW_TYPES
from services.scoring import CRITERIA_LABEL, VERDICT_LABEL, criteria_rates, question_score, total_score, verdict_counts
from utils.errors import AppError, StorageError
from utils.validator import EvidenceSnapshot, verify

logger = logging.getLogger(__name__)

EVAL_CHUNKS = 5  # 문항당 AI에 제공하는 코드 조각 수(09 문서 4.4절)
PARENT_ANSWER_CHARS = 300
_PATH_LIKE = re.compile(r"[\w.\-]+(?:/[\w.\-]+)+")


def _unknown_paths(text: str, known: set[str]) -> list[str]:
    return sorted({p for p in _PATH_LIKE.findall(text) if "." in p.rsplit("/", 1)[-1] and p not in known})


@dataclass
class QuestionEvaluation:
    """검증을 마친 문항 평가(저장 직전 형태)."""
    data: dict
    original_verdict: str
    downgraded: bool


def verify_evaluation(result: AnswerEvaluationResult, snap: EvidenceSnapshot, known_paths: set[str]) -> QuestionEvaluation:
    """무효 근거를 제거하고, 유효 근거가 없으면 판단 보류로 낮춘다(AI 판단을 덮어쓰는 유일한 경우, 09 문서 4.4절)."""
    checks = [verify(ev, snap) for ev in result.evidence]
    valid = [c.evidence.model_dump() for c in checks if c.valid]
    invalid = [c for c in checks if not c.valid]
    verdict = result.verdict
    scores = result.scores.model_dump()
    incorrect = list(result.incorrect_points)
    downgraded = False
    if verdict != "UNDETERMINED" and not valid:
        verdict, downgraded = "UNDETERMINED", True
        scores = {k: None for k in scores}
        incorrect = []  # 근거로 확인되지 않은 '잘못된 설명' 주장은 보존하지 않는다
    if verdict == "UNDETERMINED":
        scores = {k: None for k in scores}
    stray = _unknown_paths(result.reasoning + "\n" + result.model_answer, known_paths)
    if stray:
        logger.warning("평가 문구에 분석 대상이 아닌 파일 경로가 있음: %s", stray[:5])
    data = {
        "status": "DONE", "verdict": verdict,
        "score_code_understanding": scores["code_understanding"], "score_technical_accuracy": scores["technical_accuracy"],
        "score_specificity": scores["specificity"], "score_problem_solving": scores["problem_solving"],
        "score_logic": scores["logic"], "question_score": question_score(scores),
        "reasoning": result.reasoning, "evidence_json": valid, "invalid_evidence_count": len(invalid),
        "original_verdict": result.verdict if downgraded else None,
        "missing_points_json": list(result.missing_points), "incorrect_points_json": incorrect,
        "model_answer": result.model_answer, "weak_topics_json": list(result.weak_topics),
    }
    return QuestionEvaluation(data, result.verdict, downgraded)


@dataclass
class EvaluationReport:
    done: int
    failed: int
    skipped: int  # 이미 평가가 끝나 건너뛴 문항
    ai_calls: int

    @property
    def ok(self) -> bool:
        return self.failed == 0


def _parent_context(q, by_id: dict) -> str:
    if q.kind != "FOLLOW_UP":
        return "없음"
    parent = by_id.get(q.parent_question_id)
    if parent is None:
        return "없음"
    ans = (parent.answer.content if parent.answer else "")[:PARENT_ANSWER_CHARS]
    return f"직전 질문: {parent.content}\n직전 답변(요약): {ans}"


FORBIDDEN_PHRASES = ("합격", "불합격", "직접 작성하지", "채용")  # 09 문서 4.5절 4: 발견 시 경고 기록
ANSWER_SUMMARY_CHARS = 150


def _score_summary(total: int | None, rates: dict, counts: dict) -> str:
    lines = [f"종합 점수: {total}점" if total is not None else "종합 점수: 평가 가능 항목 없음"]
    for c, label in CRITERIA_LABEL.items():
        lines.append(f"- {label}: " + (f"{round(rates[c] * 100)}점" if rates[c] is not None else "평가 제외"))
    lines.append("판정 분포: " + ", ".join(f"{VERDICT_LABEL[k]} {v}" for k, v in counts.items()))
    return "\n".join(lines)


def verify_final(result: FinalEvaluationResult, valid_orders: set[int], undetermined_orders: set[int],
                 allowed: set[tuple[str, int, int]]) -> dict:
    """총평 검증: 복습 위치는 검증된 근거 목록 안에서만, 문항 번호는 실제 번호만, 판단 보류 문항만 근거로 한 취약점은 제외."""
    topics = []
    for t in result.weak_topics:
        orders = [o for o in t.related_question_orders if o in valid_orders]
        if not orders or all(o in undetermined_orders for o in orders):
            continue
        locs = [loc.model_dump() for loc in t.review_locations if (loc.file_path, loc.start_line, loc.end_line) in allowed]
        topics.append({"topic": t.topic, "related_question_orders": orders, "review_locations": locs, "advice": t.advice})
    text = result.overall_feedback + " " + " ".join(result.strengths) + " ".join(t["advice"] for t in topics)
    hit = [w for w in FORBIDDEN_PHRASES if w in text]
    if hit:
        logger.warning("총평에 판정·채용 관련 표현이 있음: %s", hit)
    return {"overall_feedback": result.overall_feedback, "strengths": list(result.strengths), "weak_topics": topics}


def finalize_interview(db, ai, interview_id: int, budget: CallBudget) -> bool:
    """문항 평가가 모두 끝난 면접의 점수를 코드로 계산해 저장하고 final_evaluation으로 총평을 만든다(06 문서 5.4절 3~4).

    총평 생성에 실패해도 점수와 문항별 결과는 유지한다(final_feedback_json에 오류 코드만 저장). 총평 성공 여부를 반환.
    """
    iv = repo.get_interview_detail(db, interview_id)
    asked = sorted((q for q in iv.questions if q.status == "ASKED"), key=lambda q: q.order_no)
    evs = [(q, q.answer.evaluation) for q in asked]
    rates = criteria_rates([{c: getattr(e, f"score_{c}") for c in CRITERIA_LABEL} for _, e in evs])
    total = total_score(rates)
    counts = verdict_counts(e.verdict for _, e in evs)
    percent = {c: (round(r * 100, 1) if r is not None else None) for c, r in rates.items()}

    allowed: set[tuple[str, int, int]] = set()
    results = []
    for q, e in evs:
        for item in e.evidence_json or []:
            allowed.add((item["file_path"], item["start_line"], item["end_line"]))
        results.append({"order": q.order_no, "kind": "꼬리질문" if q.kind == "FOLLOW_UP" else "기본 질문", "question": q.content,
                        "answer_summary": q.answer.content[:ANSWER_SUMMARY_CHARS], "verdict": VERDICT_LABEL[e.verdict],
                        "question_score": e.question_score, "missing_points": e.missing_points_json or [],
                        "incorrect_points": e.incorrect_points_json or [], "weak_topics": e.weak_topics_json or []})
    variables = {
        "interview_type_label": INTERVIEW_TYPES[iv.interview_type], "difficulty_label": DIFFICULTIES[iv.difficulty],
        "score_summary": _score_summary(total, rates, counts), "question_results": results,
        "allowed_review_locations": [{"file_path": f, "start_line": a, "end_line": b} for f, a, b in sorted(allowed)] or "없음",
    }
    feedback: dict
    before = budget.used
    ok = True
    try:
        result = ai.run("final_evaluation", variables, FinalEvaluationResult, budget=budget)
        feedback = verify_final(result.data, {q.order_no for q in asked},
                                {q.order_no for q, e in evs if e.verdict == "UNDETERMINED"}, allowed)
    except AppError as exc:
        logger.warning("총평 생성 실패: %s %s", exc.code, exc.detail)
        feedback, ok = {"error": exc.code}, False
    finally:
        repo.add_ai_calls(db, interview_id, budget.used - before)
    repo.save_interview_result(db, interview_id, total, percent, counts, feedback)
    return ok


RETRY_ATTEMPTS_PER_QUESTION = 2  # 재시도 한도: 실패한 문항마다 (첫 시도 + 형식 오류 재요청 1회)
FINAL_CALLS = 1  # 총평(final_evaluation)용으로 항상 남겨 두는 호출


def effective_limit(total_questions: int, used: int, pending_questions: int, manual_retry: bool) -> int:
    """이번 평가 실행의 호출 상한.

    첫 실행은 면접당 상한(2N+6)을 그대로 쓴다. 사용자가 [평가 다시 시도]를 누른 재실행은 실패한 문항마다 2회와 총평 1회를
    추가로 허용하되, 재시도로 늘어나는 총량에는 천장(2N회)을 둔다. 즉 한 면접의 호출은 4N+6회를 넘지 않는다(기록서 7.40).
    """
    base = call_limit(total_questions)
    if not manual_retry:
        return base
    needed = used + RETRY_ATTEMPTS_PER_QUESTION * pending_questions + FINAL_CALLS
    return min(base + 2 * total_questions, max(base, needed))


def evaluate_interview(db, ai, interview_id: int, on_progress: Callable[[int, int], None] | None = None) -> EvaluationReport:
    """모든 문항을 평가한다. 이미 평가된 문항은 건너뛰므로 실패 후 다시 호출하면 실패한 문항만 다시 평가된다.

    on_progress(i, n): i번째 문항 평가를 시작할 때 호출. 마지막에 면접 상태를 COMPLETED(전부 성공) 또는
    EVALUATION_FAILED(일부 실패)로 바꾼다.
    """
    iv = repo.get_interview_detail(db, interview_id)
    if iv is None:
        raise StorageError(f"면접 {interview_id} 없음")
    asked = sorted((q for q in iv.questions if q.status == "ASKED"), key=lambda q: q.order_no)
    if iv.status == "COMPLETED":
        if (iv.final_feedback_json or {}).get("error"):  # 총평만 실패한 면접: 총평만 다시 생성
            budget = CallBudget(limit=effective_limit(iv.total_questions, iv.ai_call_count, 0, True), used=iv.ai_call_count)
            finalize_interview(db, ai, interview_id, budget)
            return EvaluationReport(0, 0, len(asked), budget.used - iv.ai_call_count)
        return EvaluationReport(0, 0, len(asked), 0)
    if len(asked) < iv.total_questions or any(q.answer is None for q in asked):
        raise StorageError(f"면접 {interview_id}: 모든 문항에 답변한 뒤에 평가할 수 있습니다.")
    manual_retry = iv.status != "IN_PROGRESS"  # 평가를 한 번이라도 거친 면접의 재실행 = 사용자가 누른 [평가 다시 시도]
    pending = sum(1 for q in asked if q.answer.evaluation is None or q.answer.evaluation.status != "DONE")
    limit = effective_limit(iv.total_questions, iv.ai_call_count, pending, manual_retry)
    repo.set_interview_status(db, interview_id, "EVALUATING")

    parts = repo.load_collection_parts(db, iv.analysis_id)
    docs = build_docs(_collection_from_db(parts).files)
    index = RetrieverIndex([c for d in docs for c in split_chunks(d)])
    known = {d.path for d in docs}
    by_id = {q.id: q for q in iv.questions}
    # 문항 평가는 총평용 1회를 남기고 쓴다: 문항 평가 재요청이 많아도 총평 호출이 막히지 않게 한다.
    budget = CallBudget(limit=limit - FINAL_CALLS, used=iv.ai_call_count)
    model = getattr(getattr(ai, "provider", None), "model", None)
    version = getattr(ai, "prompt_version", None)
    done = failed = skipped = 0
    n = len(asked)
    try:
        for i, q in enumerate(asked, start=1):
            if q.answer.evaluation is not None and q.answer.evaluation.status == "DONE":
                skipped += 1
                continue
            if on_progress:
                on_progress(i, n)
            hits = index.search(q.content + " " + q.answer.content, k=EVAL_CHUNKS, boost_ids=q.target_chunks_json or [])
            chunks = [h.chunk for h in hits]
            variables = {
                "difficulty_label": DIFFICULTIES[iv.difficulty],
                "question_kind": "꼬리질문" if q.kind == "FOLLOW_UP" else "기본 질문",
                "parent_context": _parent_context(q, by_id), "question": q.content,
                "question_intent": q.intent or "", "expected_points": q.expected_points_json or [],
                "answer": q.answer.content, "code_chunks": render_chunks(chunks),
            }
            try:
                result = ai.run("answer_evaluation", variables, AnswerEvaluationResult, budget=budget)
                ev = verify_evaluation(result.data, EvidenceSnapshot(docs, chunks), known)
                repo.save_evaluation(db, q.answer.id, {**ev.data, "ai_model": result.meta.model, "prompt_version": result.meta.prompt_version})
                done += 1
            except AppError as exc:
                logger.warning("문항 %s 평가 실패: %s %s", q.order_no, exc.code, exc.detail)
                repo.save_evaluation(db, q.answer.id, {"status": "FAILED", "error_code": exc.code,
                                                       "ai_model": model, "prompt_version": version})
                failed += 1
    finally:
        repo.add_ai_calls(db, interview_id, budget.used - iv.ai_call_count)
    if failed:
        repo.set_interview_status(db, interview_id, "EVALUATION_FAILED")
        return EvaluationReport(done, failed, skipped, budget.used - iv.ai_call_count)
    final_budget = CallBudget(limit=limit, used=budget.used)
    finalize_interview(db, ai, interview_id, final_budget)  # 총평 실패는 면접 완료를 막지 않는다
    budget = final_budget
    repo.set_interview_status(db, interview_id, "COMPLETED")
    return EvaluationReport(done, failed, skipped, budget.used - iv.ai_call_count)
