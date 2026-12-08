"""ORM 모델 — 07 데이터베이스 설계서 3절의 7개 테이블.

설계 대비 추가: source_file.file_no(분석 내 파일 순번, chunk_id "{file_no}:{start}-{end}"와 연결 — 8단계 5번 결정).
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from database.connection import utcnow


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "project"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    github_url: Mapped[str] = mapped_column(String(300))
    owner: Mapped[str] = mapped_column(String(100))
    repo_name: Mapped[str] = mapped_column(String(100))
    full_name: Mapped[str] = mapped_column(String(201), unique=True)  # 소문자 정규화
    default_branch: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    analyses: Mapped[list["Analysis"]] = relationship(back_populates="project", cascade="all, delete-orphan",
                                                    passive_deletes=True, order_by="Analysis.started_at")


class Analysis(Base):
    __tablename__ = "analysis"
    __table_args__ = (
        UniqueConstraint("project_id", "commit_sha"),
        CheckConstraint("status IN ('RUNNING','COMPLETED','FAILED')", name="ck_analysis_status"),
        Index("ix_analysis_project", "project_id", "started_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id", ondelete="CASCADE"))
    commit_sha: Mapped[str] = mapped_column(String(40))
    branch: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20))
    error_code: Mapped[str | None] = mapped_column(String(50))
    error_detail: Mapped[str | None] = mapped_column(String(300))
    tree_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    total_file_count: Mapped[int] = mapped_column(Integer, default=0)
    analyzed_file_count: Mapped[int] = mapped_column(Integer, default=0)
    tech_stack_json: Mapped[list | None] = mapped_column(JSON)
    features_json: Mapped[list | None] = mapped_column(JSON)
    file_roles_json: Mapped[list | None] = mapped_column(JSON)
    summary: Mapped[str | None] = mapped_column(Text)
    limitations_json: Mapped[dict | None] = mapped_column(JSON)
    ai_model: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)

    project: Mapped["Project"] = relationship(back_populates="analyses")
    files: Mapped[list["SourceFile"]] = relationship(back_populates="analysis", cascade="all, delete-orphan",
                                                  passive_deletes=True, order_by="SourceFile.id")
    interviews: Mapped[list["Interview"]] = relationship(back_populates="analysis", cascade="all, delete-orphan",
                                                       passive_deletes=True)


class SourceFile(Base):
    __tablename__ = "source_file"
    __table_args__ = (
        UniqueConstraint("analysis_id", "path"),
        UniqueConstraint("analysis_id", "file_no"),
        CheckConstraint("status IN ('INCLUDED','EXCLUDED')", name="ck_source_status"),
        CheckConstraint("status = 'INCLUDED' OR exclude_reason IS NOT NULL", name="ck_source_reason"),
        CheckConstraint("status = 'INCLUDED' OR content IS NULL", name="ck_source_no_content"),
        CheckConstraint("(status = 'INCLUDED') = (file_no IS NOT NULL)", name="ck_source_file_no"),
        Index("ix_source_file_analysis", "analysis_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("analysis.id", ondelete="CASCADE"))
    file_no: Mapped[int | None] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(1000))
    blob_sha: Mapped[str | None] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    language: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    exclude_reason: Mapped[str | None] = mapped_column(String(30))
    exclude_detail: Mapped[str | None] = mapped_column(String(200))
    content: Mapped[str | None] = mapped_column(Text)
    line_count: Mapped[int | None] = mapped_column(Integer)
    symbols_json: Mapped[list | None] = mapped_column(JSON)
    role_summary: Mapped[str | None] = mapped_column(Text)

    analysis: Mapped["Analysis"] = relationship(back_populates="files")


class Interview(Base):
    __tablename__ = "interview"
    __table_args__ = (
        CheckConstraint("interview_type IN ('STRUCTURE','TECH_STACK','SOURCE_CODE','PROBLEM_SOLVING','COMPREHENSIVE')",
                        name="ck_interview_type"),
        CheckConstraint("difficulty IN ('EASY','NORMAL','HARD')", name="ck_interview_difficulty"),
        CheckConstraint("total_questions IN (3,5,10,15)", name="ck_interview_total"),
        CheckConstraint("status IN ('IN_PROGRESS','EVALUATING','COMPLETED','EVALUATION_FAILED')", name="ck_interview_status"),
        CheckConstraint("total_score IS NULL OR (total_score BETWEEN 0 AND 100)", name="ck_interview_score"),
        Index("ix_interview_analysis", "analysis_id", "started_at"),
        Index("ix_interview_started", "started_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("analysis.id", ondelete="CASCADE"))
    interview_type: Mapped[str] = mapped_column(String(20))
    difficulty: Mapped[str] = mapped_column(String(10))
    total_questions: Mapped[int] = mapped_column(Integer)
    follow_up_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="IN_PROGRESS")
    total_score: Mapped[int | None] = mapped_column(Integer)
    criteria_scores_json: Mapped[dict | None] = mapped_column(JSON)
    verdict_counts_json: Mapped[dict | None] = mapped_column(JSON)
    final_feedback_json: Mapped[dict | None] = mapped_column(JSON)
    ai_call_count: Mapped[int] = mapped_column(Integer, default=0)
    ai_model: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)

    analysis: Mapped["Analysis"] = relationship(back_populates="interviews")
    questions: Mapped[list["Question"]] = relationship(back_populates="interview", cascade="all, delete-orphan",
                                                    passive_deletes=True, order_by="Question.id")


class Question(Base):
    __tablename__ = "question"
    __table_args__ = (
        UniqueConstraint("interview_id", "order_no"),
        CheckConstraint("kind IN ('BASE','FOLLOW_UP')", name="ck_question_kind"),
        CheckConstraint("status IN ('PLANNED','ASKED','DROPPED')", name="ck_question_status"),
        CheckConstraint("order_no IS NULL OR order_no >= 1", name="ck_question_order"),
        CheckConstraint("kind = 'FOLLOW_UP' OR parent_question_id IS NULL", name="ck_question_base_parent"),
        CheckConstraint("kind = 'BASE' OR parent_question_id IS NOT NULL", name="ck_question_followup_parent"),
        CheckConstraint("(status = 'ASKED') = (order_no IS NOT NULL)", name="ck_question_asked_order"),
        Index("ix_question_interview", "interview_id", "status", "order_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    interview_id: Mapped[int] = mapped_column(ForeignKey("interview.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10))
    order_no: Mapped[int | None] = mapped_column(Integer)
    plan_no: Mapped[int | None] = mapped_column(Integer)
    parent_question_id: Mapped[int | None] = mapped_column(ForeignKey("question.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    related_files_json: Mapped[list | None] = mapped_column(JSON)
    target_chunks_json: Mapped[list | None] = mapped_column(JSON)
    intent: Mapped[str | None] = mapped_column(Text)
    expected_points_json: Mapped[list | None] = mapped_column(JSON)
    follow_up_reason: Mapped[str | None] = mapped_column(Text)
    normalized_text: Mapped[str] = mapped_column(Text)
    asked_at: Mapped[datetime | None] = mapped_column(DateTime)

    interview: Mapped["Interview"] = relationship(back_populates="questions")
    answer: Mapped[Optional["Answer"]] = relationship(back_populates="question", cascade="all, delete-orphan",
                                                 passive_deletes=True, uselist=False)


class Answer(Base):
    __tablename__ = "answer"
    __table_args__ = (CheckConstraint("length(content) BETWEEN 1 AND 3000", name="ck_answer_length"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    question_id: Mapped[int] = mapped_column(ForeignKey("question.id", ondelete="CASCADE"), unique=True)
    content: Mapped[str] = mapped_column(Text)
    char_count: Mapped[int] = mapped_column(Integer)
    submit_token: Mapped[str] = mapped_column(String(64), unique=True)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    question: Mapped["Question"] = relationship(back_populates="answer")
    evaluation: Mapped[Optional["Evaluation"]] = relationship(back_populates="answer", cascade="all, delete-orphan",
                                                         passive_deletes=True, uselist=False)


class Evaluation(Base):
    __tablename__ = "evaluation"
    __table_args__ = (
        CheckConstraint("status IN ('DONE','FAILED')", name="ck_eval_status"),
        CheckConstraint("verdict IS NULL OR verdict IN ('MATCH','PARTIAL','MISMATCH','UNDETERMINED')", name="ck_eval_verdict"),
        CheckConstraint("score_code_understanding IS NULL OR score_code_understanding BETWEEN 0 AND 35", name="ck_eval_s1"),
        CheckConstraint("score_technical_accuracy IS NULL OR score_technical_accuracy BETWEEN 0 AND 25", name="ck_eval_s2"),
        CheckConstraint("score_specificity IS NULL OR score_specificity BETWEEN 0 AND 20", name="ck_eval_s3"),
        CheckConstraint("score_problem_solving IS NULL OR score_problem_solving BETWEEN 0 AND 10", name="ck_eval_s4"),
        CheckConstraint("score_logic IS NULL OR score_logic BETWEEN 0 AND 10", name="ck_eval_s5"),
        CheckConstraint("question_score IS NULL OR question_score BETWEEN 0 AND 100", name="ck_eval_qscore"),
        CheckConstraint(
            "verdict IS NOT 'UNDETERMINED' OR (score_code_understanding IS NULL AND score_technical_accuracy IS NULL "
            "AND score_specificity IS NULL AND score_problem_solving IS NULL AND score_logic IS NULL)",
            name="ck_eval_undetermined_no_score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    answer_id: Mapped[int] = mapped_column(ForeignKey("answer.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(10))
    verdict: Mapped[str | None] = mapped_column(String(15))
    score_code_understanding: Mapped[int | None] = mapped_column(Integer)
    score_technical_accuracy: Mapped[int | None] = mapped_column(Integer)
    score_specificity: Mapped[int | None] = mapped_column(Integer)
    score_problem_solving: Mapped[int | None] = mapped_column(Integer)
    score_logic: Mapped[int | None] = mapped_column(Integer)
    question_score: Mapped[int | None] = mapped_column(Integer)
    reasoning: Mapped[str | None] = mapped_column(Text)
    evidence_json: Mapped[list | None] = mapped_column(JSON)
    invalid_evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    original_verdict: Mapped[str | None] = mapped_column(String(15))
    missing_points_json: Mapped[list | None] = mapped_column(JSON)
    incorrect_points_json: Mapped[list | None] = mapped_column(JSON)
    model_answer: Mapped[str | None] = mapped_column(Text)
    weak_topics_json: Mapped[list | None] = mapped_column(JSON)
    error_code: Mapped[str | None] = mapped_column(String(50))
    ai_model: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(20))
    evaluated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    answer: Mapped["Answer"] = relationship(back_populates="evaluation")
