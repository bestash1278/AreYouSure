"""저장·조회 함수 (07 DB 설계서 5·6절, 06 아키텍처 설계서 9절).

화면과 서비스는 ORM 세션을 직접 다루지 않고 이 모듈의 함수만 사용한다.
반환값은 세션 밖에서도 읽을 수 있도록 dict 또는 expire되지 않은 ORM 객체로 돌려준다.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.connection import Database, utcnow
from database.models import Analysis, Answer, Evaluation, Interview, Project, Question, SourceFile
from utils.errors import DuplicateProjectError, StorageError


# ---------- 재실행 시 상태 복구 (06 문서 9절) ----------
def recover_stale_states(db: Database) -> dict[str, int]:
    """프로그램이 처리 중에 종료되어 남은 상태를 정리한다."""
    with db.session() as s:
        a = s.execute(update(Analysis).where(Analysis.status == "RUNNING")
                      .values(status="FAILED", error_code="M-NET-01", error_detail="처리 중 프로그램 종료",
                              finished_at=utcnow())).rowcount
        i = s.execute(update(Interview).where(Interview.status == "EVALUATING")
                      .values(status="EVALUATION_FAILED")).rowcount
    return {"analysis_failed": a or 0, "interview_evaluation_failed": i or 0}


# ---------- 프로젝트·분석 ----------
def find_project_id(db: Database, full_name: str) -> int | None:
    with db.session() as s:
        return s.scalar(select(Project.id).where(Project.full_name == full_name.lower()))


def create_project_with_analysis(db: Database, repo, commit) -> tuple[int, int]:
    """프로젝트와 RUNNING 분석을 한 트랜잭션으로 만든다. 같은 저장소면 DuplicateProjectError."""
    full_name = repo.full_name.lower()
    try:
        with db.session() as s:
            project = Project(github_url=f"https://github.com/{repo.full_name}", owner=repo.owner,
                              repo_name=repo.repo, full_name=full_name, default_branch=repo.default_branch,
                              description=repo.description)
            analysis = Analysis(project=project, commit_sha=commit.sha, branch=commit.branch, status="RUNNING")
            s.add_all([project, analysis])
            s.flush()
            return project.id, analysis.id
    except IntegrityError:
        raise DuplicateProjectError("이미 등록된 저장소", project_id=find_project_id(db, full_name)) from None


def save_collection(db: Database, analysis_id: int, collection, docs) -> None:
    """수집 결과(통과 파일 원문·제외 목록)를 저장한다. AI 분석이 실패해도 파일로 재분석할 수 있게 먼저 저장."""
    with db.session() as s:
        analysis = s.get(Analysis, analysis_id)
        if analysis is None:
            raise StorageError(f"분석 {analysis_id} 없음")
        s.execute(delete(SourceFile).where(SourceFile.analysis_id == analysis_id))
        for doc, f in zip(docs, collection.files):
            s.add(SourceFile(analysis_id=analysis_id, file_no=doc.file_no, path=f.path, blob_sha=f.blob_sha,
                             size_bytes=f.size, language=f.language, status="INCLUDED", content=f.content,
                             line_count=doc.line_count,
                             symbols_json=[{"kind": x.kind, "name": x.name, "start": x.start, "end": x.end} for x in doc.symbols]))
        for e in collection.excluded:
            s.add(SourceFile(analysis_id=analysis_id, path=e.path, size_bytes=e.size or 0, status="EXCLUDED",
                             exclude_reason=e.reason, exclude_detail=(e.detail or None)))
        analysis.tree_truncated = collection.tree_truncated
        analysis.total_file_count = collection.total_file_count
        analysis.analyzed_file_count = len(collection.files)


def _item_json(item) -> dict:
    return {
        "name": item.name, **item.detail, "status": item.status,
        "evidence": [e.model_dump() for e in item.evidence],
        "invalid": [{"reason": r, "evidence": e.model_dump()} for r, e in item.invalid],
    }


def save_analysis_result(db: Database, analysis_id: int, outcome) -> None:
    with db.session() as s:
        analysis = s.get(Analysis, analysis_id)
        analysis.summary = outcome.summary
        analysis.tech_stack_json = [_item_json(t) for t in outcome.tech_stack]
        analysis.features_json = [_item_json(f) for f in outcome.features]
        analysis.file_roles_json = outcome.file_roles
        analysis.limitations_json = {
            "notes": outcome.unanalyzed_notes,
            "provided_chunks": [c.chunk_id for c in outcome.provided_chunks],
            "leftover_chunk_count": outcome.leftover_chunk_count,
            "code_chars": outcome.code_chars,
            "evidence_stats": outcome.evidence_stats,
            "rule_based_tech": outcome.rule_based_tech,
        }
        analysis.ai_model = getattr(outcome.ai_meta, "model", None)
        analysis.prompt_version = getattr(outcome.ai_meta, "prompt_version", None)
        roles = {r["file_path"]: r["role"] for r in outcome.file_roles}
        for f in analysis.files:
            if f.path in roles:
                f.role_summary = roles[f.path]
        analysis.status = "COMPLETED"
        analysis.error_code = analysis.error_detail = None
        analysis.finished_at = utcnow()


def mark_analysis_failed(db: Database, analysis_id: int, code: str, detail: str = "") -> None:
    with db.session() as s:
        analysis = s.get(Analysis, analysis_id)
        if analysis is not None:
            analysis.status = "FAILED"
            analysis.error_code = code
            analysis.error_detail = (detail or "")[:300]
            analysis.finished_at = utcnow()


def mark_analysis_running(db: Database, analysis_id: int) -> None:
    with db.session() as s:
        analysis = s.get(Analysis, analysis_id)
        analysis.status = "RUNNING"
        analysis.error_code = analysis.error_detail = None
        analysis.started_at = utcnow()
        analysis.finished_at = None


def load_collection_parts(db: Database, analysis_id: int) -> dict:
    """저장된 수집 결과를 재분석용으로 읽는다 (GitHub 재요청 없음)."""
    with db.session() as s:
        a = s.get(Analysis, analysis_id, options=[selectinload(Analysis.files), selectinload(Analysis.project)])
        if a is None:
            raise StorageError(f"분석 {analysis_id} 없음")
        included = sorted((f for f in a.files if f.status == "INCLUDED"), key=lambda f: f.file_no)
        excluded = [f for f in a.files if f.status == "EXCLUDED"]
        return {
            "project": {"owner": a.project.owner, "repo": a.project.repo_name, "full_name": a.project.full_name,
                        "html_url": a.project.github_url, "default_branch": a.project.default_branch,
                        "description": a.project.description},
            "commit_sha": a.commit_sha, "branch": a.branch, "status": a.status,
            "tree_truncated": a.tree_truncated, "total_file_count": a.total_file_count,
            "included": [(f.path, f.blob_sha or "", f.size_bytes, f.language or "", f.content or "") for f in included],
            "excluded": [(f.path, f.exclude_reason, f.size_bytes, f.exclude_detail or "") for f in excluded],
        }


def list_projects(db: Database) -> list[dict]:
    """S01 프로젝트 목록: 프로젝트별 최신 분석 1건과 함께."""
    with db.session() as s:
        latest = (select(Analysis.project_id, func.max(Analysis.id).label("aid"))
                  .group_by(Analysis.project_id).subquery())
        rows = s.execute(
            select(Project, Analysis).join(latest, latest.c.project_id == Project.id)
            .join(Analysis, Analysis.id == latest.c.aid).order_by(Project.created_at.desc(), Project.id.desc())
        ).all()
        return [{"project_id": p.id, "full_name": p.full_name, "display_name": f"{p.owner}/{p.repo_name}",
                 "github_url": p.github_url,
                 "analysis_id": a.id, "status": a.status, "branch": a.branch, "commit_sha": a.commit_sha,
                 "error_code": a.error_code, "created_at": p.created_at} for p, a in rows]


def get_analysis(db: Database, analysis_id: int) -> dict[str, Any] | None:
    """S03 분석 결과 화면용. 파일 원문은 포함하지 않는다."""
    with db.session() as s:
        a = s.get(Analysis, analysis_id, options=[selectinload(Analysis.files), selectinload(Analysis.project)])
        if a is None:
            return None
        return {
            "analysis_id": a.id, "project_id": a.project_id, "full_name": a.project.full_name,
            "display_name": f"{a.project.owner}/{a.project.repo_name}",
            "github_url": a.project.github_url, "status": a.status, "error_code": a.error_code,
            "error_detail": a.error_detail, "commit_sha": a.commit_sha, "branch": a.branch,
            "summary": a.summary, "tech_stack": a.tech_stack_json or [], "features": a.features_json or [],
            "file_roles": a.file_roles_json or [], "limitations": a.limitations_json or {},
            "total_file_count": a.total_file_count, "analyzed_file_count": a.analyzed_file_count,
            "tree_truncated": a.tree_truncated, "ai_model": a.ai_model, "started_at": a.started_at,
            "finished_at": a.finished_at,
            "included_files": [{"path": f.path, "language": f.language, "line_count": f.line_count,
                                "role": f.role_summary} for f in a.files if f.status == "INCLUDED"],
            "excluded_files": [{"path": f.path, "reason": f.exclude_reason, "detail": f.exclude_detail}
                               for f in a.files if f.status == "EXCLUDED"],
        }


def get_file_lines(db: Database, analysis_id: int, path: str, start: int, end: int) -> list[str] | None:
    """근거 카드에 실제 코드 줄을 보여주기 위해 저장된 파일에서 해당 줄만 읽는다."""
    with db.session() as s:
        content = s.scalar(select(SourceFile.content).where(SourceFile.analysis_id == analysis_id,
                                                            SourceFile.path == path, SourceFile.status == "INCLUDED"))
    if content is None:
        return None
    lines = content.replace("\r\n", "\n").split("\n")
    if start < 1 or end > len(lines) or start > end:
        return None
    return lines[start - 1:end]


def latest_analysis_id(db: Database, project_id: int) -> int | None:
    with db.session() as s:
        return s.scalar(select(func.max(Analysis.id)).where(Analysis.project_id == project_id))


# ---------- 면접 (9~13번 항목에서 사용) ----------
def create_interview(db: Database, analysis_id: int, interview_type: str, difficulty: str, total_questions: int,
                     follow_up_enabled: bool, planned: list[dict], ai_model: str | None = None,
                     prompt_version: str | None = None, ai_call_count: int = 0) -> int:
    """면접과 기본 질문 계획을 저장하고 1번 문항을 출제 상태로 만든다(한 트랜잭션)."""
    if not planned:
        raise StorageError("기본 질문 계획이 비어 있음")
    with db.session() as s:
        iv = Interview(analysis_id=analysis_id, interview_type=interview_type, difficulty=difficulty,
                       total_questions=total_questions, follow_up_enabled=follow_up_enabled,
                       ai_model=ai_model, prompt_version=prompt_version, ai_call_count=ai_call_count)
        s.add(iv)
        s.flush()
        for i, q in enumerate(planned):
            s.add(Question(interview_id=iv.id, kind="BASE", status="ASKED" if i == 0 else "PLANNED",
                           order_no=1 if i == 0 else None, plan_no=q["plan_no"], category=q["category"],
                           content=q["content"], intent=q.get("intent"), expected_points_json=q.get("expected_points"),
                           target_chunks_json=q.get("target_chunk_ids"), related_files_json=q.get("related_files"),
                           normalized_text=q["normalized_text"], asked_at=utcnow() if i == 0 else None))
        return iv.id


def save_answer(db: Database, question_id: int, content: str, submit_token: str) -> tuple[int, bool]:
    """답변 저장. 이미 답변이 있으면 저장하지 않고 (기존 id, False)를 돌려준다(멱등 제출)."""
    with db.session() as s:
        existing = s.scalar(select(Answer.id).where(Answer.question_id == question_id))
        if existing is not None:
            return existing, False
    try:
        with db.session() as s:
            ans = Answer(question_id=question_id, content=content, char_count=len(content), submit_token=submit_token)
            s.add(ans)
            s.flush()
            return ans.id, True
    except IntegrityError:
        with db.session() as s:
            existing = s.scalar(select(Answer.id).where(Answer.question_id == question_id))
        if existing is None:
            raise StorageError("답변 저장 실패") from None
        return existing, False


def add_ai_calls(db: Database, interview_id: int, count: int) -> None:
    """면접의 AI 호출 수를 누적한다(실패한 호출도 상한 계산에 포함)."""
    if count <= 0:
        return
    with db.session() as s:
        s.execute(update(Interview).where(Interview.id == interview_id)
                  .values(ai_call_count=Interview.ai_call_count + count))


def apply_next_question(db: Database, interview_id: int, parent_question_id: int, follow_up: dict | None,
                        reason: str | None) -> int | None:
    """답변 직후 다음 문항을 확정한다(한 트랜잭션, 06 문서 5.3절 4단계).

    follow_up이 있으면 꼬리질문을 다음 순번으로 출제하고 뒤쪽 기본 후보 1개를 DROPPED 처리한다.
    없으면 plan_no가 가장 작은 PLANNED 기본 질문을 출제한다. reason은 내부 판단 사유로만 저장한다.
    parent_question_id가 더 이상 마지막 출제 문항이 아니면(이미 다음 문항이 확정됨) 아무것도 하지 않고 None.
    """
    with db.session() as s:
        asked = list(s.scalars(select(Question).where(Question.interview_id == interview_id, Question.status == "ASKED")
                               .order_by(Question.order_no)))
        if not asked or asked[-1].id != parent_question_id:
            return None
        parent = asked[-1]
        planned = list(s.scalars(select(Question).where(Question.interview_id == interview_id, Question.status == "PLANNED")
                                 .order_by(Question.plan_no)))
        if not planned:
            return None
        if follow_up is not None:
            planned[-1].status = "DROPPED"
            nxt = Question(interview_id=interview_id, kind="FOLLOW_UP", status="ASKED", order_no=parent.order_no + 1,
                           parent_question_id=parent.id, category=parent.category, content=follow_up["content"],
                           intent=follow_up.get("intent"), expected_points_json=follow_up.get("expected_points"),
                           target_chunks_json=follow_up.get("target_chunk_ids"),
                           related_files_json=follow_up.get("related_files"), follow_up_reason=reason,
                           normalized_text=follow_up["normalized_text"], asked_at=utcnow())
            s.add(nxt)
        else:
            nxt = planned[0]
            nxt.status = "ASKED"
            nxt.order_no = parent.order_no + 1
            nxt.asked_at = utcnow()
            if reason:
                parent.follow_up_reason = reason  # 꼬리질문이 필요 없다고 판단한 내부 사유
        s.flush()
        return nxt.id


def list_interviews(db: Database, project_id: int | None = None, limit: int | None = None) -> list[dict]:
    with db.session() as s:
        q = (select(Interview, Analysis, Project).join(Analysis, Interview.analysis_id == Analysis.id)
             .join(Project, Analysis.project_id == Project.id)
             .order_by(Interview.started_at.desc(), Interview.id.desc()))
        if project_id is not None:
            q = q.where(Project.id == project_id)
        if limit:
            q = q.limit(limit)
        return [{"interview_id": iv.id, "project_id": p.id, "full_name": p.full_name,
                 "display_name": f"{p.owner}/{p.repo_name}", "type": iv.interview_type,
                 "difficulty": iv.difficulty, "total_questions": iv.total_questions, "status": iv.status,
                 "total_score": iv.total_score, "started_at": iv.started_at} for iv, a, p in s.execute(q).all()]


def get_interview_detail(db: Database, interview_id: int) -> Interview | None:
    """S06 결과 화면용: 질문·답변·평가를 한 번에 적재(N+1 방지)."""
    with db.session() as s:
        return s.scalar(
            select(Interview).where(Interview.id == interview_id).options(
                selectinload(Interview.analysis).selectinload(Analysis.project),
                selectinload(Interview.questions).selectinload(Question.answer).selectinload(Answer.evaluation),
            )
        )


# ---------- 평가 저장 (8단계 11번) ----------
_EVAL_FIELDS = ("status", "verdict", "score_code_understanding", "score_technical_accuracy", "score_specificity",
                "score_problem_solving", "score_logic", "question_score", "reasoning", "evidence_json",
                "invalid_evidence_count", "original_verdict", "missing_points_json", "incorrect_points_json",
                "model_answer", "weak_topics_json", "error_code", "ai_model", "prompt_version")


def save_evaluation(db: Database, answer_id: int, data: dict) -> int:
    """문항 단위 평가 저장(answer_id당 1개). 실패 문항을 다시 평가하면 같은 행을 덮어쓴다."""
    unknown = set(data) - set(_EVAL_FIELDS)
    if unknown:
        raise StorageError(f"알 수 없는 평가 필드: {sorted(unknown)}")
    with db.session() as s:
        ev = s.scalar(select(Evaluation).where(Evaluation.answer_id == answer_id))
        if ev is None:
            ev = Evaluation(answer_id=answer_id, status=data["status"])
            s.add(ev)
        for field in _EVAL_FIELDS:
            setattr(ev, field, data.get(field))  # 지정하지 않은 필드는 비운다(이전 실패 기록 제거)
        ev.evaluated_at = utcnow()
        s.flush()
        return ev.id


def set_interview_status(db: Database, interview_id: int, status: str) -> None:
    with db.session() as s:
        values = {"status": status}
        if status == "COMPLETED":
            values["finished_at"] = utcnow()
        s.execute(update(Interview).where(Interview.id == interview_id).values(**values))


def save_interview_result(db: Database, interview_id: int, total_score: int | None, criteria_scores: dict,
                          verdict_counts: dict, final_feedback: dict | None) -> None:
    """종합 점수·항목별 점수(0~100 또는 None=평가 제외)·판정 분포·총평을 저장한다(면접 상태는 따로 바꾼다)."""
    with db.session() as s:
        s.execute(update(Interview).where(Interview.id == interview_id).values(
            total_score=total_score, criteria_scores_json=criteria_scores, verdict_counts_json=verdict_counts,
            final_feedback_json=final_feedback))
