"""면접 생성·진행 상태 조회 (06 문서 5.2절·9절, 08 문서 4.3절).

DB가 진실 공급원이다. 화면은 interview_id만 보관하고 현재 문항·진행률은 매번 DB에서 읽는다.
답변 제출·꼬리질문은 submit_answer/advance_interview, 평가(11번)는 이후 항목에서 추가한다.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from database import repository as repo
from services.ai_service import CallBudget
from services.code_analyzer import build_docs
from services.project_service import _collection_from_db
from services.question_service import MAX_CONSECUTIVE_FOLLOW_UPS, InterviewSettings, decide_follow_up, plan_base_questions
from utils.errors import AnalysisNotReadyError, AnswerTooLongError, AnswerValidationError, StorageError

logger = logging.getLogger(__name__)


def call_limit(total_questions: int) -> int:
    """면접당 AI 호출 상한: 계획 1 + 꼬리질문 판단 최대 N-1 + 평가 N + 최종 1 + 재시도 여유 (06 문서 10절)."""
    return 2 * total_questions + 6


def start_interview(db, ai, project_id: int, settings: InterviewSettings) -> int:
    """분석 완료 확인 → 기본 질문 N개 계획 → 면접·질문 저장(1번 문항 출제). 실패하면 면접을 만들지 않는다."""
    analysis_id = repo.latest_analysis_id(db, project_id)
    analysis = repo.get_analysis(db, analysis_id) if analysis_id else None
    if analysis is None or analysis["status"] != "COMPLETED":
        raise AnalysisNotReadyError(f"프로젝트 {project_id} 분석 상태: {analysis['status'] if analysis else '없음'}")

    parts = repo.load_collection_parts(db, analysis_id)
    docs = build_docs(_collection_from_db(parts).files)
    budget = CallBudget(limit=call_limit(settings.total_questions))
    report = plan_base_questions(docs, analysis, settings, ai, budget=budget)
    model = getattr(getattr(ai, "provider", None), "model", None)
    return repo.create_interview(
        db, analysis_id, settings.interview_type, settings.difficulty, settings.total_questions,
        settings.follow_up_enabled, report.questions, ai_model=model,
        prompt_version=getattr(ai, "prompt_version", None), ai_call_count=budget.used,
    )


def _build_index(db, analysis_id: int):
    from services.code_analyzer import split_chunks
    from services.code_retriever import RetrieverIndex
    parts = repo.load_collection_parts(db, analysis_id)
    docs = build_docs(_collection_from_db(parts).files)
    return RetrieverIndex([c for d in docs for c in split_chunks(d)])


def _q_dict(q) -> dict:
    return {"content": q.content, "intent": q.intent, "category": q.category, "expected_points": q.expected_points_json or [],
            "target_chunks": q.target_chunks_json or [], "related_files": q.related_files_json or []}


def advance_interview(db, ai, interview_id: int) -> "Progress":
    """답변이 저장된 마지막 문항 뒤의 다음 문항을 확정한다 (06 문서 5.3절 4단계).

    이미 다음 문항이 확정됐거나 마지막 문항이면 아무것도 하지 않는다. 실패(네트워크 등)하면 예외를 올리고 답변은 그대로 둔다.
    [다시 시도]는 이 함수만 다시 호출한다.
    """
    iv = repo.get_interview_detail(db, interview_id)
    if iv is None:
        raise StorageError(f"면접 {interview_id} 없음")
    asked = sorted((q for q in iv.questions if q.status == "ASKED"), key=lambda q: q.order_no)
    current = asked[-1] if asked else None
    remaining = iv.total_questions - len(asked)
    if iv.status != "IN_PROGRESS" or current is None or current.answer is None or remaining <= 0:
        return get_progress(db, interview_id)

    streak = 0
    for q in reversed(asked):
        if q.kind != "FOLLOW_UP":
            break
        streak += 1
    # 평가(질문당 1회 + 최종 1회)에 쓸 호출은 꼬리질문 판단이 소진하지 않도록 남겨 둔다.
    limit = call_limit(iv.total_questions)
    can_ask_ai = (iv.follow_up_enabled and streak < MAX_CONSECUTIVE_FOLLOW_UPS
                  and iv.ai_call_count + 1 <= limit - (iv.total_questions + 1))
    decision = None
    if can_ask_ai:
        budget = CallBudget(limit=limit, used=iv.ai_call_count)
        existing = [_q_dict(q) for q in iv.questions if q.status in ("ASKED", "PLANNED")]
        try:
            decision = decide_follow_up(_q_dict(current), current.answer.content, existing, remaining,
                                        iv.difficulty, _build_index(db, iv.analysis_id), ai, budget=budget)
        finally:
            repo.add_ai_calls(db, interview_id, budget.used - iv.ai_call_count)
        if decision.skipped:
            logger.info("꼬리질문 생략 interview=%s question=%s 사유=%s", interview_id, current.id, decision.skipped)
    follow_up = decision.question if decision and decision.need_follow_up else None
    repo.apply_next_question(db, interview_id, current.id, follow_up, decision.reason if decision else None)
    return get_progress(db, interview_id)


def submit_answer(db, ai, interview_id: int, question_id: int, text: str, submit_token: str,
                  max_chars: int = 3_000) -> "Progress":
    """답변 검증·저장 후 다음 문항을 결정한다 (06 문서 5.3절).

    같은 문항에 답변이 이미 있으면 저장하지 않고 현재 진행 상태를 돌려준다(중복 제출 방지).
    다음 문항 결정이 실패해도 답변은 저장된 상태로 남으며, advance_interview로 다시 시도한다.
    """
    content = (text or "").strip()
    if not content:
        raise AnswerValidationError("빈 답변")
    if len(content) > max_chars:
        raise AnswerTooLongError(f"{len(content)}자 > {max_chars}자")
    iv = repo.get_interview_detail(db, interview_id)
    if iv is None:
        raise StorageError(f"면접 {interview_id} 없음")
    question = next((q for q in iv.questions if q.id == question_id), None)
    if question is None or question.status != "ASKED":
        raise StorageError(f"면접 {interview_id}에 출제되지 않은 문항 {question_id}")
    if iv.status != "IN_PROGRESS":
        return get_progress(db, interview_id)
    _, created = repo.save_answer(db, question_id, content, submit_token)
    if not created:
        return get_progress(db, interview_id)
    return advance_interview(db, ai, interview_id)


@dataclass
class Progress:
    interview_id: int
    project_id: int
    display_name: str
    interview_type: str
    difficulty: str
    status: str
    total: int
    current_no: int
    question: dict | None
    answered: bool
    follow_up_enabled: bool
    ai_call_count: int
    question_answer: str | None = None  # 현재 문항에 저장된 답변(다음 문항 결정 재시도 화면용)

    @property
    def next_pending(self) -> bool:
        """답변은 저장됐지만 다음 문항이 아직 확정되지 않음(다음 질문 생성 실패 후 [다시 시도] 대상)."""
        return self.status == "IN_PROGRESS" and self.answered and self.current_no < self.total

    @property
    def all_answered(self) -> bool:
        """마지막 문항까지 답변 완료. 평가는 8단계 11번 항목에서 연결한다."""
        return self.status == "IN_PROGRESS" and self.answered and self.current_no >= self.total

    @property
    def percent(self) -> float:
        done = self.current_no - (0 if self.answered else 1)
        return max(0.0, min(1.0, done / self.total)) if self.total else 0.0


def get_progress(db, interview_id: int) -> Progress:
    iv = repo.get_interview_detail(db, interview_id)
    if iv is None:
        raise StorageError(f"면접 {interview_id} 없음")
    asked = sorted((q for q in iv.questions if q.status == "ASKED"), key=lambda q: q.order_no)
    current = asked[-1] if asked else None
    question = None
    if current is not None:
        parent_no = None
        if current.parent_question_id:
            parent = next((q for q in iv.questions if q.id == current.parent_question_id), None)
            parent_no = parent.order_no if parent else None
        question = {"id": current.id, "order_no": current.order_no, "kind": current.kind, "category": current.category,
                    "content": current.content, "related_files": current.related_files_json or [],
                    "parent_order_no": parent_no}
    project = iv.analysis.project
    return Progress(
        interview_id=iv.id, project_id=project.id, display_name=f"{project.owner}/{project.repo_name}",
        interview_type=iv.interview_type, difficulty=iv.difficulty, status=iv.status, total=iv.total_questions,
        current_no=current.order_no if current else 0, question=question,
        answered=bool(current and current.answer), follow_up_enabled=iv.follow_up_enabled,
        ai_call_count=iv.ai_call_count, question_answer=current.answer.content if current and current.answer else None,
    )
