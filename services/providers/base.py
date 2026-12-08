"""AI 제공자 인터페이스 (08 API 명세서 3.1절). 제공자 교체는 이 인터페이스 구현으로 한다."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class AIRawResponse:
    text: str  # 모델이 반환한 JSON 문자열
    model: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


class AIProvider(Protocol):
    name: str
    model: str

    def generate_json(self, system_prompt: str, user_prompt: str, json_schema: dict,
                      timeout_s: int = 60) -> AIRawResponse: ...
