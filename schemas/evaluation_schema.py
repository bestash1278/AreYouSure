"""answer_evaluation · final_evaluation 응답 스키마 (09 문서 3.2, 4.4~4.5절)."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from schemas.common import Evidence, Strict


class Scores(Strict):
    code_understanding: int | None = Field(ge=0, le=35)
    technical_accuracy: int | None = Field(ge=0, le=25)
    specificity: int | None = Field(ge=0, le=20)
    problem_solving: int | None = Field(ge=0, le=10)
    logic: int | None = Field(ge=0, le=10)


CRITERIA_MAX = {
    "code_understanding": 35,
    "technical_accuracy": 25,
    "specificity": 20,
    "problem_solving": 10,
    "logic": 10,
}


class AnswerEvaluationResult(Strict):
    verdict: Literal["MATCH", "PARTIAL", "MISMATCH", "UNDETERMINED"]
    scores: Scores
    reasoning: str
    evidence: list[Evidence] = Field(max_length=3)
    correct_points: list[str]
    missing_points: list[str]
    incorrect_points: list[str]
    model_answer: str
    weak_topics: list[str] = Field(max_length=3)

    @model_validator(mode="after")
    def _verdict_rules(self):
        values = self.scores.model_dump().values()
        if self.verdict == "UNDETERMINED" and any(v is not None for v in values):
            raise ValueError("판단 보류(UNDETERMINED)이면 모든 점수는 null이어야 합니다.")
        # 근거가 없는 불일치·일치 등은 형식 오류가 아니라 evaluation_service가 판단 보류로 낮춘다(09 문서 4.4절 ③④).
        return self


class ReviewLocation(Strict):
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class WeakTopic(Strict):
    topic: str
    related_question_orders: list[int]
    review_locations: list[ReviewLocation]
    advice: str


class FinalEvaluationResult(Strict):
    overall_feedback: str
    strengths: list[str] = Field(max_length=3)
    weak_topics: list[WeakTopic] = Field(max_length=5)
