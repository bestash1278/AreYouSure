"""기본 질문 계획 생성 (06 문서 5.2절, 09 문서 4.2절).

DB에 의존하지 않는 순수 로직으로 작성해 단위 테스트한다(DB 연결은 interview_service).
- 면접 유형에 맞는 코드 조각을 골라 question_generation 프롬프트에 제공한다.
- 응답을 검증한다: 대상 조각 존재, 관련 파일 실재, 유형 일치, 질문 간 중복.
- 유효 질문이 N개 미만이면 1회 더 요청해 합친다. 그래도 부족하면 면접 시작 실패.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from schemas.question_schema import FollowUpResult, QuestionPlanResult
from services.code_analyzer import Chunk, SourceDoc, render_chunks, split_chunks
from utils.errors import AIResponseFormatError
from utils.text import is_duplicate, normalize

INTERVIEW_TYPES = {
    "STRUCTURE": "프로젝트 구조",
    "TECH_STACK": "기술 스택",
    "SOURCE_CODE": "소스코드 이해도",
    "PROBLEM_SOLVING": "문제 해결",
    "COMPREHENSIVE": "종합 면접",
}
DIFFICULTIES = {"EASY": "쉬움", "NORMAL": "보통", "HARD": "어려움"}
QUESTION_COUNTS = (3, 5, 10, 15)
QUESTION_CODE_BUDGET = 30_000  # 질문 생성 프롬프트의 코드 입력 상한(초기값)

_ERROR_HANDLING = re.compile(r"\b(catch|throw|throws|raise|except|Exception|Error|validate|valid|orElseThrow|ResponseEntity\.status)\b")
_STRUCTURE_HINTS = ("application", "main", "app.", "config", "controller", "router", "routes", "security", "filter", "index.")
_LOGIC_HINTS = ("service", "domain", "core", "util", "handler", "manager", "provider", "repository", "store", "hook")


@dataclass(frozen=True)
class InterviewSettings:
    interview_type: str
    difficulty: str
    total_questions: int
    follow_up_enabled: bool = True

    def __post_init__(self):
        if self.interview_type not in INTERVIEW_TYPES:
            raise ValueError("면접 유형이 올바르지 않습니다.")
        if self.difficulty not in DIFFICULTIES:
            raise ValueError("난이도가 올바르지 않습니다.")
        if self.total_questions not in QUESTION_COUNTS:
            raise ValueError("질문 수는 3, 5, 10, 15 중 하나여야 합니다.")


def _is_test(path: str) -> bool:
    p = path.lower()
    return "/test" in p or p.startswith("test") or "test." in p or ".spec." in p


def _score_chunk(chunk: Chunk, doc: SourceDoc, interview_type: str, evidence_paths: set[str]) -> float:
    path = chunk.path.lower()
    name = path.rsplit("/", 1)[-1]
    score = 0.0
    if chunk.path in evidence_paths:
        score += 3  # 분석에서 근거로 확인된 파일
    if _is_test(chunk.path):
        score -= 5
    code_lang = doc.language in ("java", "python", "javascript", "typescript", "kotlin")
    if interview_type == "STRUCTURE":
        score += 4 * any(h in name for h in _STRUCTURE_HINTS) + 2 * (doc.language == "config")
    elif interview_type == "TECH_STACK":
        score += 4 * (doc.language == "config") + 2 * any(h in name for h in ("config", "security", "application"))
    elif interview_type == "SOURCE_CODE":
        score += 4 * any(h in path for h in _LOGIC_HINTS) + 2 * code_lang + min(len(chunk.symbols), 3)
    elif interview_type == "PROBLEM_SOLVING":
        score += min(len(_ERROR_HANDLING.findall(chunk.text)), 6) + 1 * code_lang
    else:  # COMPREHENSIVE: 코드 위주로 고르게
        score += 2 * code_lang + 1 * any(h in path for h in _LOGIC_HINTS + _STRUCTURE_HINTS)
    if doc.language == "markdown":
        score -= 2  # 문서보다 코드 기반 질문 우선
    return score


def select_question_chunks(docs: list[SourceDoc], interview_type: str, evidence_paths: set[str],
                           budget: int = QUESTION_CODE_BUDGET) -> list[Chunk]:
    """유형 점수가 높은 조각부터, 한 파일이 독점하지 않도록 파일당 최대 2개씩 예산 안에서 고른다."""
    scored = []
    for doc in docs:
        for c in split_chunks(doc):
            scored.append((_score_chunk(c, doc, interview_type, evidence_paths), c))
    scored.sort(key=lambda x: (-x[0], x[1].file_no, x[1].start))
    picked: list[Chunk] = []
    per_file: dict[int, int] = {}
    used = 0
    for score, c in scored:
        if score <= 0 and picked:
            break
        if per_file.get(c.file_no, 0) >= 2:
            continue
        size = len(c.render()) + 2
        if used + size > budget:
            continue
        picked.append(c)
        per_file[c.file_no] = per_file.get(c.file_no, 0) + 1
        used += size
    picked.sort(key=lambda c: (c.file_no, c.start))
    return picked


def _prompt_variables(analysis: dict, settings: InterviewSettings, chunks: list[Chunk]) -> dict:
    techs = [t for t in analysis.get("tech_stack", []) if t.get("status") == "확인"]
    feats = [f for f in analysis.get("features", []) if f.get("status") == "확인"]
    return {
        "interview_type_label": INTERVIEW_TYPES[settings.interview_type],
        "difficulty_label": DIFFICULTIES[settings.difficulty],
        "question_count": str(settings.total_questions),
        "analysis_summary": analysis.get("summary") or "없음",
        "tech_stack_list": "\n".join(f"- {t['name']} ({t.get('category', '')})" for t in techs) or "없음",
        "feature_list": "\n".join(f"- {f['name']}: {f.get('description', '')}" for f in feats) or "없음",
        "code_chunks": render_chunks(chunks),
    }


@dataclass
class PlanReport:
    questions: list[dict]
    rejected: dict[str, int]
    ai_calls: int
    provided_chunks: int


def _validate(result: QuestionPlanResult, settings: InterviewSettings, chunk_ids: set[str],
              file_paths: set[str], accepted: list[dict], rejected: dict[str, int]) -> None:
    for q in result.questions:
        targets = [cid for cid in q.target_chunk_ids if cid in chunk_ids]
        if not targets:
            rejected["NO_VALID_CHUNK"] = rejected.get("NO_VALID_CHUNK", 0) + 1
            continue
        if is_duplicate(q.content, [a["content"] for a in accepted]):
            rejected["DUPLICATE"] = rejected.get("DUPLICATE", 0) + 1
            continue
        category = q.category
        if settings.interview_type != "COMPREHENSIVE" and category != settings.interview_type:
            category = settings.interview_type  # 유형 고정 면접은 범주를 면접 유형으로 맞춘다
            rejected["CATEGORY_FIXED"] = rejected.get("CATEGORY_FIXED", 0) + 1
        accepted.append({
            "plan_no": len(accepted) + 1,
            "category": category,
            "content": q.content.strip(),
            "intent": q.intent,
            "expected_points": q.expected_points,
            "target_chunk_ids": targets,
            "related_files": [p for p in q.related_files if p in file_paths],
            "normalized_text": normalize(q.content),
        })


MAX_CONSECUTIVE_FOLLOW_UPS = 2  # 연속 꼬리질문 상한(초기값, 09 문서 4.3절)
FOLLOW_UP_CHUNKS = 5  # 꼬리질문 프롬프트에 제공하는 코드 조각 수(09 문서 4.3절)
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[가-힣]{2,}")


def _keywords(text: str) -> set[str]:
    """답변 연관성 검사용 핵심어: 영문 식별자(camelCase 포함)와 2자 이상 한글 단어."""
    from services.code_retriever import tokenize
    words = {w.lower() for w in _WORD.findall(text) if not w.isascii()}
    return words | set(tokenize(text))


def _related(a: str, b: str) -> bool:
    """두 글 사이에 공통 핵심어가 있는가. 한글은 조사를 고려해 앞 2글자 이상이 같으면 같은 단어로 본다."""
    ka, kb = _keywords(a), _keywords(b)
    if ka & kb:
        return True
    ko_a = [w for w in ka if not w.isascii()]
    ko_b = [w for w in kb if not w.isascii()]
    return any(x[:2] == y[:2] for x in ko_a for y in ko_b)


@dataclass
class FollowUpDecision:
    need_follow_up: bool
    reason: str
    question: dict | None  # 확정된 꼬리질문(저장용 dict) 또는 None
    skipped: str | None = None  # 꼬리질문을 만들지 않은 이유(DUPLICATE·NOT_RELATED·NO_VALID_CHUNK·FORMAT_ERROR·BUDGET)
    ai_calls: int = 0


def decide_follow_up(question: dict, answer: str, existing: list[dict], remaining: int, difficulty: str,
                     index, ai, budget=None) -> FollowUpDecision:
    """직전 답변을 보고 꼬리질문을 확정한다 (06 문서 5.3절, 09 문서 4.3절·5.1·5.2절).

    호출 조건(남은 문항·연속 횟수·꼬리질문 사용 여부)은 호출하는 쪽(interview_service)이 판단한다.
    question/existing 항목: content, intent, category, target_chunks, expected_points, related_files.
    형식 오류·예산 소진·검증 실패는 꼬리질문 없이 진행(skipped에 사유). 네트워크 오류는 그대로 올린다.
    """
    from utils.errors import AIBudgetExceededError

    hits = index.search(answer + " " + question["content"], k=FOLLOW_UP_CHUNKS, boost_ids=question.get("target_chunks") or [])
    chunks = [h.chunk for h in hits]
    chunk_ids = {c.chunk_id for c in chunks}
    variables = {
        "difficulty_label": DIFFICULTIES[difficulty],
        "question": question["content"],
        "question_intent": question.get("intent") or "",
        "expected_points": question.get("expected_points") or [],
        "answer": answer,
        "existing_questions": "\n".join(f"- {e['content']}" for e in existing) or "없음",
        "remaining_count": str(remaining),
        "code_chunks": render_chunks(chunks),
    }
    before = budget.used if budget is not None else 0
    try:
        result = ai.run("follow_up_question", variables, FollowUpResult, budget=budget)
    except AIResponseFormatError:
        return FollowUpDecision(False, "", None, "FORMAT_ERROR", (budget.used - before) if budget else 0)
    except AIBudgetExceededError:
        return FollowUpDecision(False, "", None, "BUDGET", (budget.used - before) if budget else 0)
    calls = (budget.used - before) if budget else result.meta.attempts
    data = result.data
    if not data.need_follow_up or data.question is None:
        return FollowUpDecision(False, data.reason, None, None, calls)

    q = data.question
    targets = [c for c in q.target_chunk_ids if c in chunk_ids]
    if not targets:
        return FollowUpDecision(False, data.reason, None, "NO_VALID_CHUNK", calls)
    if is_duplicate(q.content, [e["content"] for e in existing]) or any(
            e.get("category") == question.get("category") and set(e.get("target_chunks") or []) == set(targets)
            and is_duplicate(q.intent, [e.get("intent") or ""], threshold=0.5) for e in existing):
        return FollowUpDecision(False, data.reason, None, "DUPLICATE", calls)
    if not (_related(q.content, answer) or _related(data.reason, answer)):
        return FollowUpDecision(False, data.reason, None, "NOT_RELATED", calls)
    paths = {c.path for c in chunks}
    return FollowUpDecision(True, data.reason, {
        "content": q.content.strip(), "intent": q.intent, "expected_points": q.expected_points,
        "target_chunk_ids": targets, "related_files": [p for p in q.related_files if p in paths],
        "normalized_text": normalize(q.content),
    }, None, calls)


def plan_base_questions(docs: list[SourceDoc], analysis: dict, settings: InterviewSettings, ai, budget=None) -> PlanReport:
    evidence_paths = {e["file_path"] for item in analysis.get("tech_stack", []) + analysis.get("features", [])
                      for e in item.get("evidence", [])}
    chunks = select_question_chunks(docs, settings.interview_type, evidence_paths)
    chunk_ids = {c.chunk_id for c in chunks}
    file_paths = {d.path for d in docs}
    variables = _prompt_variables(analysis, settings, chunks)
    accepted: list[dict] = []
    rejected: dict[str, int] = {}
    calls = 0
    for _ in range(2):  # 부족하면 1회 추가 요청
        result = ai.run("question_generation", variables, QuestionPlanResult, budget=budget)
        calls += result.meta.attempts
        _validate(result.data, settings, chunk_ids, file_paths, accepted, rejected)
        if len(accepted) >= settings.total_questions:
            break
    if len(accepted) < settings.total_questions:
        raise AIResponseFormatError(
            f"유효한 기본 질문이 부족함: {len(accepted)}/{settings.total_questions} (제외 사유 {rejected})")
    return PlanReport(accepted[: settings.total_questions], rejected, calls, len(chunks))
