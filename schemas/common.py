"""AI 응답 공통 요소 (09 AI 프롬프트 설계서 3절)."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    """스키마에 없는 필드를 거부한다."""

    model_config = ConfigDict(extra="forbid")


class Evidence(Strict):
    """근거 1개. 스키마는 필드 형태만 검사한다.

    범위(시작 ≤ 끝, 최대 41줄)·발췌 줄 수(20줄 이하) 같은 값의 적정성은 utils/validator.verify가 근거 단위로 판단해
    위반한 근거만 무효 처리한다(근거 하나 때문에 응답 전체가 실패하지 않도록, 09 문서 3.1절·3.2절 정정).
    """

    chunk_id: str = Field(description="제공된 코드 조각의 chunk_id")
    file_path: str
    start_line: int
    end_line: int
    code_excerpt: str = Field(description="해당 라인의 코드 원문, 20줄 이하")
    explanation: str = Field(description="이 근거가 판정을 뒷받침하는 이유(300자 이내)")
