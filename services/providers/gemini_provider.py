"""Gemini API 제공자 — Requests로 REST 직접 호출 (08 API 명세서 3.2절).

- 요청 형식은 2026-11-30 공식 문서 기준: generationConfig.responseFormat.text{mimeType, schema}.
  이 필드를 서버가 인식하지 못하면(400) 이전 형식(responseMimeType/responseJsonSchema)으로 1회 시도한다.
- API 키는 x-goog-api-key 헤더로만 보내고 URL·로그·예외 메시지에 넣지 않는다.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Callable

import requests

from services.providers.base import AIRawResponse
from utils.errors import AIConfigError, AIResponseFormatError, AIUnavailableError, ExternalServiceError

logger = logging.getLogger(__name__)

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9.\-]*$")


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, session: requests.Session | None = None,
                 temperature: float = 0.2, max_retries: int = 2, thinking_level: str = "low",
                 sleep: Callable[[float], None] = time.sleep):
        if not api_key:
            raise AIConfigError("GEMINI_API_KEY 없음")
        if not model:
            raise AIConfigError("AI_MODEL 없음")
        if not _MODEL_RE.match(model):
            # 예: .env에 "AI_MODEL=AI_MODEL=..."처럼 중복 입력한 경우 (7.21 실측 사례)
            raise AIConfigError(f"AI_MODEL 형식 오류: 영문 소문자·숫자·점·하이픈만 사용할 수 있습니다 (입력값: {model[:60]})")
        self.model = model
        self._api_key = api_key
        self._session = session or requests.Session()
        self._temperature = temperature
        self._max_retries = max_retries
        self._sleep = sleep
        self.schema_mode = "responseFormat"  # 실제로 받아들여진 구조화 출력 방식(기록용)
        self.thinking_level = thinking_level  # 서버가 거부하면 ""로 바꾸고 모델 기본값 사용

    def __repr__(self) -> str:  # 키 비노출
        return f"GeminiProvider(model={self.model!r})"

    # ---------- 요청 본문 ----------
    def _body(self, system_prompt: str, user_prompt: str, schema: dict, mode: str) -> dict:
        config: dict = {"temperature": self._temperature}
        if self.thinking_level:
            config["thinkingConfig"] = {"thinkingLevel": self.thinking_level}
        if mode == "responseFormat":
            config["responseFormat"] = {"text": {"mimeType": "APPLICATION_JSON", "schema": schema}}
        else:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = schema
        return {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": config,
        }

    # ---------- 호출 ----------
    def generate_json(self, system_prompt: str, user_prompt: str, json_schema: dict,
                      timeout_s: int = 60) -> AIRawResponse:
        url = f"{API_BASE}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        mode = self.schema_mode
        fallback_used = False
        attempt = 0
        while True:
            started = time.perf_counter()
            try:
                resp = self._session.post(url, headers=headers, json=self._body(system_prompt, user_prompt, json_schema, mode),
                                          timeout=timeout_s)
            except requests.Timeout as exc:
                # 응답 대기 시간 초과는 서버가 아직 처리 중일 수 있어 재시도하면 대기만 늘어난다.
                raise AIUnavailableError(f"Gemini 응답 시간 초과({timeout_s}초): {type(exc).__name__}") from None
            except requests.ConnectionError as exc:
                if attempt < self._max_retries:
                    attempt += 1
                    self._sleep(2 ** attempt)
                    continue
                raise ExternalServiceError(f"Gemini 연결 실패: {type(exc).__name__}") from None
            latency = int((time.perf_counter() - started) * 1000)
            status = resp.status_code
            logger.info("Gemini %s -> %s (%d ms)", self.model, status, latency)

            if status == 200:
                self.schema_mode = mode
                return self._parse(resp, latency)
            message = self._error_message(resp)
            if status == 400 and self.thinking_level and "thinking" in message.lower():
                logger.warning("thinkingConfig 미지원 응답 — 사고 수준 설정 없이 재시도")
                self.thinking_level = ""
                continue
            if status == 400 and not fallback_used and ("responseFormat" in message or "response_format" in message):
                fallback_used, mode = True, "legacy"
                logger.warning("responseFormat 미지원 응답 — 이전 구조화 출력 형식으로 재시도")
                continue
            if status in (401, 403):
                raise AIConfigError(f"Gemini 인증 실패 HTTP {status}")
            if status == 404:
                raise AIConfigError(f"모델을 찾을 수 없음: {self.model} — {message[:150]}")
            if status == 400:
                raise AIResponseFormatError(f"Gemini 요청 거부 HTTP 400: {message[:200]}")
            if status == 429 or status >= 500:
                if attempt < self._max_retries:
                    wait = self._retry_wait(resp, attempt)
                    attempt += 1
                    logger.warning("Gemini HTTP %s — %.0f초 후 재시도 (%d/%d)", status, wait, attempt, self._max_retries)
                    self._sleep(wait)
                    continue
                raise AIUnavailableError(f"Gemini HTTP {status}: {message[:200]}")
            raise ExternalServiceError(f"Gemini HTTP {status}")

    RETRY_WAITS = (5.0, 15.0)  # 서버 혼잡(429/503) 시 대기 초 — 일시적 혼잡이 풀릴 시간을 둔다

    def _retry_wait(self, resp: requests.Response, attempt: int) -> float:
        """Retry-After 헤더가 있으면 따르고(최대 30초), 없으면 RETRY_WAITS를 쓴다."""
        header = (getattr(resp, "headers", None) or {}).get("retry-after") or (getattr(resp, "headers", None) or {}).get("Retry-After")
        if header and str(header).isdigit():
            return min(float(header), 30.0)
        return self.RETRY_WAITS[min(attempt, len(self.RETRY_WAITS) - 1)]

    @staticmethod
    def _error_message(resp: requests.Response) -> str:
        try:
            return str((resp.json().get("error") or {}).get("message", ""))
        except ValueError:
            return ""

    def _parse(self, resp: requests.Response, latency: int) -> AIRawResponse:
        try:
            data = resp.json()
        except ValueError:
            raise AIResponseFormatError("Gemini 응답이 JSON이 아님") from None
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "없음")
            raise AIResponseFormatError(f"응답 후보 없음 (blockReason={reason})")
        cand = candidates[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text.strip():
            raise AIResponseFormatError(f"빈 응답 (finishReason={cand.get('finishReason')})")
        usage = data.get("usageMetadata") or {}
        return AIRawResponse(
            text=text,
            model=data.get("modelVersion") or self.model,
            latency_ms=latency,
            input_tokens=usage.get("promptTokenCount"),
            output_tokens=usage.get("candidatesTokenCount"),
        )
