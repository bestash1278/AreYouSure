"""AI 호출 공통 처리 (06 문서 4절, 08 문서 3.1·4.6절, 09 문서 2절).

프롬프트 로드·렌더링 → 제공자 호출 → JSON 파싱 → Pydantic 검증 → 형식 오류 시 1회 재요청.
호출 수 상한(CallBudget)을 넘기면 호출 전에 중단한다.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from config import ROOT_DIR, Settings
from services.providers.base import AIProvider, AIRawResponse
from utils.errors import AIBudgetExceededError, AIConfigError, AIResponseFormatError
from utils.json_schema import to_provider_schema

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

PROMPTS_DIR = ROOT_DIR / "prompts"
_META_RE = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
_VAR_RE = re.compile(r"\{\{(\w+)\}\}")
_DELIMS = ("<<<", ">>>")


# ---------- 프롬프트 템플릿 ----------
@dataclass(frozen=True)
class PromptTemplate:
    name: str
    version: str
    body: str
    variables: tuple[str, ...]


def load_prompt(name: str, version: str = "v1", prompts_dir: Path = PROMPTS_DIR) -> PromptTemplate:
    path = prompts_dir / version / f"{name}.txt"
    if not path.exists():
        raise AIConfigError(f"프롬프트 파일 없음: {version}/{name}.txt")
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = _META_RE.match(text)
    if not m:
        raise AIConfigError(f"프롬프트 메타 정보 형식 오류: {name}")
    meta = dict(line.split(": ", 1) for line in m.group(1).splitlines() if ": " in line)
    variables = tuple(v.strip() for v in meta.get("variables", "").split(",") if v.strip())
    body = m.group(2).strip()
    used = set(_VAR_RE.findall(body))
    if used != set(variables):
        raise AIConfigError(f"프롬프트 변수 선언 불일치: {name}")
    return PromptTemplate(name=meta.get("name", name), version=meta.get("version", version), body=body, variables=variables)


def _to_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=1)


def _neutralize(text: str) -> str:
    """데이터 안의 구분자 문자열을 무력화해 구분자 위조를 막는다 (09 문서 2.2절)."""
    for d in _DELIMS:
        text = text.replace(d, d[0] + "​" + d[1:])
    return text


def render(template: PromptTemplate, variables: dict[str, Any]) -> str:
    missing = set(template.variables) - set(variables)
    if missing:
        raise AIConfigError(f"프롬프트 변수 누락: {sorted(missing)}")
    out = _VAR_RE.sub(lambda m: _neutralize(_to_text(variables[m.group(1)])), template.body)
    return out


# ---------- 호출 상한 ----------
@dataclass
class CallBudget:
    limit: int
    used: int = 0

    def consume(self) -> None:
        if self.used >= self.limit:
            raise AIBudgetExceededError(f"AI 호출 상한 {self.limit}회 도달")
        self.used += 1


@dataclass
class AICallMeta:
    prompt_name: str
    prompt_version: str
    model: str
    attempts: int
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class AIResult:
    data: Any
    meta: AICallMeta


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"\A```(?:json)?\s*", "", t)
        t = re.sub(r"\s*```\Z", "", t)
    return t


def _short(value: Any, limit: int = 80) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "…"


def _summarize_error(exc: Exception) -> str:
    """검증 오류를 재요청에 쓸 짧은 문장으로 만든다: 위치, 사유, 문제가 된 입력값(길면 잘라냄). 코드·답변 전문은 넣지 않는다."""
    if isinstance(exc, ValidationError):
        parts = []
        for err in exc.errors()[:5]:
            loc = ".".join(str(x) for x in err.get("loc", ()))
            item = f"{loc}: {err.get('msg')}"
            if "input" in err and err.get("type") != "missing":
                item += f" (받은 값: {_short(err['input'])})"
            parts.append(item)
        return _short("; ".join(parts), 600)
    return str(exc)[:300]


class AIService:
    def __init__(self, provider: AIProvider, prompt_version: str = "v1", prompts_dir: Path = PROMPTS_DIR,
                 timeout_s: int = 120, max_format_retries: int = 1):
        self.provider = provider
        self.prompt_version = prompt_version
        self.prompts_dir = prompts_dir
        self.timeout_s = timeout_s
        self.max_format_retries = max_format_retries
        self._system = load_prompt("common_system", prompt_version, prompts_dir).body

    def run(self, prompt_name: str, variables: dict[str, Any], schema: type[T],
            budget: CallBudget | None = None) -> AIResult:
        template = load_prompt(prompt_name, self.prompt_version, self.prompts_dir)
        user_prompt = f"[prompt:{prompt_name}]\n" + render(template, variables)
        provider_schema = to_provider_schema(schema)
        errors: list[str] = []
        total_latency = 0
        raw: AIRawResponse | None = None

        for attempt in range(1, self.max_format_retries + 2):
            if budget is not None:
                budget.consume()
            prompt = user_prompt
            if errors:
                prompt += (
                    "\n\n[이전 응답 형식 오류]\n" + errors[-1]
                    + "\n위 오류를 고쳐, 요청된 JSON 스키마에 맞는 JSON 객체 하나만 다시 출력하세요."
                )
            raw = self.provider.generate_json(self._system, prompt, provider_schema, self.timeout_s)
            total_latency += raw.latency_ms
            try:
                data = schema.model_validate(json.loads(_strip_fences(raw.text)))
            except (json.JSONDecodeError, ValidationError) as exc:
                summary = _summarize_error(exc)
                errors.append(summary)
                logger.warning("AI 응답 검증 실패 %s (시도 %d): %s", prompt_name, attempt, summary)
                continue
            meta = AICallMeta(prompt_name, template.version, raw.model, attempt, total_latency,
                              raw.input_tokens, raw.output_tokens, errors)
            return AIResult(data=data, meta=meta)

        raise AIResponseFormatError(f"{prompt_name} 응답 형식 오류: {errors[-1] if errors else ''}")


def create_provider(settings: Settings) -> AIProvider:
    """설정에 맞는 제공자를 만든다. 키·모델이 없으면 AIConfigError."""
    if settings.ai_provider == "mock":
        # API 키 없이 화면 흐름을 확인하는 데모 응답 (MockProvider 하위 클래스, 실제 AI 아님)
        from services.providers.demo_provider import DemoProvider
        return DemoProvider()
    if settings.ai_provider == "gemini":
        from services.providers.gemini_provider import GeminiProvider
        return GeminiProvider(api_key=settings.gemini_api_key, model=settings.ai_model,
                              thinking_level=settings.thinking_level)
    raise AIConfigError(f"지원하지 않는 AI_PROVIDER: {settings.ai_provider}")
