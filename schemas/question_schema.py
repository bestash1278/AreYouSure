"""question_generation · follow_up_question 응답 스키마 (09 문서 4.2~4.3절)."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from schemas.common import Strict


class QuestionDraft(Strict):
    content: str = Field(min_length=10, max_length=400)
    intent: str
    expected_points: list[str] = Field(min_length=1, max_length=4)
    target_chunk_ids: list[str] = Field(min_length=1)
    related_files: list[str]


class PlannedQuestion(QuestionDraft):
    plan_no: int = Field(ge=1)
    category: Literal["STRUCTURE", "TECH_STACK", "SOURCE_CODE", "PROBLEM_SOLVING"]


class QuestionPlanResult(Strict):
    questions: list[PlannedQuestion] = Field(min_length=1)


class FollowUpResult(Strict):
    need_follow_up: bool
    reason: str
    question: QuestionDraft | None

    @model_validator(mode="after")
    def _question_matches_flag(self):
        if self.need_follow_up != (self.question is not None):
            raise ValueError("need_follow_up이 true이면 question이 필요하고, false이면 null이어야 합니다.")
        return self
