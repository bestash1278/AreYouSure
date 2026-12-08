"""테스트·시연 예비용 모의 제공자 (06 문서 12절).

프롬프트 이름별로 미리 준비한 응답(JSON 문자열)을 순서대로 돌려준다. 외부 호출 없음.
"""
from __future__ import annotations

import re

from services.providers.base import AIRawResponse


class MockProvider:
    name = "mock"

    def __init__(self, responses: dict[str, list[str]] | None = None, model: str = "mock-model"):
        self.model = model
        self._responses = {k: list(v) for k, v in (responses or {}).items()}
        self.calls: list[dict] = []

    def add(self, prompt_name: str, *texts: str) -> None:
        self._responses.setdefault(prompt_name, []).extend(texts)

    def generate_json(self, system_prompt: str, user_prompt: str, json_schema: dict,
                      timeout_s: int = 60) -> AIRawResponse:
        match = re.search(r"\[prompt:([a-z_]+)\]", user_prompt)
        name = match.group(1) if match else "default"
        self.calls.append({"name": name, "system": system_prompt, "user": user_prompt, "schema": json_schema})
        queue = self._responses.get(name) or self._responses.get("default")
        if not queue:
            return AIRawResponse(text="{}", model=self.model, latency_ms=0)
        text = queue.pop(0) if len(queue) > 1 else queue[0]
        return AIRawResponse(text=text, model=self.model, latency_ms=0)
