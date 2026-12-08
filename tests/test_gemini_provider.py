"""8단계 4번: Gemini 제공자 요청·응답 처리 (모의 HTTP, 외부 호출 없음)."""
import json

import pytest

from config import Settings
from services.ai_service import create_provider
from services.providers.gemini_provider import GeminiProvider
from services.providers.mock_provider import MockProvider
from utils.errors import AIConfigError, AIResponseFormatError, AIUnavailableError, ExternalServiceError

KEY = "FAKE-GEMINI-KEY-123"
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


class Resp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError
        return self._data


class Session:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json})
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return r


def ok(text='{"ok": true}', parts=None):
    parts = parts or [{"text": text}]
    return Resp(200, {"candidates": [{"content": {"parts": parts}, "finishReason": "STOP"}],
                      "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 8},
                      "modelVersion": "gemini-test"})


def provider(*responses):
    s = Session(*responses)
    return GeminiProvider(api_key=KEY, model="gemini-3.5-flash", session=s, sleep=lambda x: None), s


def test_request_body_and_key_header():
    p, s = provider(ok())
    r = p.generate_json("시스템", "사용자", SCHEMA)
    call = s.calls[0]
    assert call["url"].endswith("/models/gemini-3.5-flash:generateContent") and KEY not in call["url"]
    assert call["headers"]["x-goog-api-key"] == KEY
    body = call["json"]
    assert body["systemInstruction"]["parts"][0]["text"] == "시스템"
    assert body["contents"][0]["parts"][0]["text"] == "사용자"
    fmt = body["generationConfig"]["responseFormat"]["text"]
    assert fmt["mimeType"] == "APPLICATION_JSON" and fmt["schema"] == SCHEMA
    assert json.loads(r.text) == {"ok": True} and r.input_tokens == 120 and r.output_tokens == 8
    assert KEY not in repr(p)


def test_thought_parts_ignored():
    p, _ = provider(ok(parts=[{"text": "생각 중...", "thought": True}, {"text": '{"ok": false}'}]))
    assert json.loads(p.generate_json("s", "u", SCHEMA).text) == {"ok": False}


def test_fallback_to_legacy_schema_fields():
    rejected = Resp(400, {"error": {"message": 'Invalid JSON payload received. Unknown name "responseFormat"'}})
    p, s = provider(rejected, ok())
    p.generate_json("s", "u", SCHEMA)
    cfg = s.calls[1]["json"]["generationConfig"]
    assert cfg["responseMimeType"] == "application/json" and cfg["responseJsonSchema"] == SCHEMA
    assert p.schema_mode == "legacy"


@pytest.mark.parametrize("status,err", [(401, AIConfigError), (403, AIConfigError), (404, AIConfigError)])
def test_auth_and_model_errors(status, err):
    p, s = provider(Resp(status, {"error": {"message": "x"}}))
    with pytest.raises(err) as exc:
        p.generate_json("s", "u", SCHEMA)
    assert len(s.calls) == 1 and KEY not in str(exc.value)


def test_rate_limit_retried_then_fails():
    p, s = provider(Resp(429, {"error": {"message": "RESOURCE_EXHAUSTED"}}))
    with pytest.raises(ExternalServiceError):
        p.generate_json("s", "u", SCHEMA)
    assert len(s.calls) == 3


def test_server_error_then_success():
    p, s = provider(Resp(503, {"error": {"message": "busy"}}), ok())
    assert p.generate_json("s", "u", SCHEMA).text == '{"ok": true}' and len(s.calls) == 2


def test_blocked_or_empty_response():
    p, _ = provider(Resp(200, {"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}))
    with pytest.raises(AIResponseFormatError):
        p.generate_json("s", "u", SCHEMA)
    p2, _ = provider(ok(parts=[{"text": "  "}]))
    with pytest.raises(AIResponseFormatError):
        p2.generate_json("s", "u", SCHEMA)


def test_bad_request_not_retried():
    p, s = provider(Resp(400, {"error": {"message": "schema too deep"}}))
    with pytest.raises(AIResponseFormatError):
        p.generate_json("s", "u", SCHEMA)
    assert len(s.calls) == 1


def test_create_provider_requires_key_and_model():
    with pytest.raises(AIConfigError):
        create_provider(Settings(ai_provider="gemini", gemini_api_key="", ai_model="m"))
    with pytest.raises(AIConfigError):
        create_provider(Settings(ai_provider="gemini", gemini_api_key="k", ai_model=""))
    with pytest.raises(AIConfigError):
        create_provider(Settings(ai_provider="openai"))
    assert isinstance(create_provider(Settings(ai_provider="mock")), MockProvider)
    assert isinstance(create_provider(Settings(ai_provider="gemini", gemini_api_key="k", ai_model="m")), GeminiProvider)


def test_thinking_level_sent_and_dropped_if_rejected():
    rejected = Resp(400, {"error": {"message": 'Unknown name "thinkingConfig" at generation_config'}})
    p, s = provider(rejected, ok())
    p.generate_json("s", "u", SCHEMA)
    assert s.calls[0]["json"]["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert "thinkingConfig" not in s.calls[1]["json"]["generationConfig"] and p.thinking_level == ""


def test_read_timeout_not_retried():
    import requests
    p, s = provider(requests.ReadTimeout("slow"))
    with pytest.raises(ExternalServiceError) as exc:
        p.generate_json("s", "u", SCHEMA, timeout_s=120)
    assert len(s.calls) == 1 and "시간 초과(120초)" in str(exc.value)


def test_connection_error_retried():
    import requests
    p, s = provider(requests.ConnectionError("down"))
    with pytest.raises(ExternalServiceError):
        p.generate_json("s", "u", SCHEMA)
    assert len(s.calls) == 3


def test_404_detail_includes_server_message():
    p, _ = provider(Resp(404, {"error": {"message": "models/x is not found for API version v1beta"}}))
    with pytest.raises(AIConfigError) as exc:
        p.generate_json("s", "u", SCHEMA)
    assert "not found for API version" in exc.value.detail and KEY not in exc.value.detail


@pytest.mark.parametrize("bad", ["AI_MODEL=gemini-3.1-flash-lite", "gemini 3.1", "Gemini-3.1", "models/gemini"])
def test_invalid_model_name_is_config_error(bad):
    with pytest.raises(AIConfigError) as exc:
        GeminiProvider(api_key=KEY, model=bad, session=Session(ok()))
    assert exc.value.code == "M-AI-03"


def test_overloaded_503_waits_longer_and_reports_ai_unavailable():
    waits = []
    s = Session(Resp(503, {"error": {"message": "This model is currently experiencing high demand."}}))
    p = GeminiProvider(api_key=KEY, model="gemini-3.1-flash-lite", session=s, sleep=waits.append)
    with pytest.raises(AIUnavailableError) as exc:
        p.generate_json("s", "u", SCHEMA)
    assert waits == [5.0, 15.0] and len(s.calls) == 3
    assert exc.value.code == "M-AI-01" and "high demand" in exc.value.detail


def test_retry_after_header_respected():
    r = Resp(429, {"error": {"message": "quota"}})
    r.headers = {"retry-after": "7"}
    waits = []
    s = Session(r, ok())
    p = GeminiProvider(api_key=KEY, model="m1", session=s, sleep=waits.append)
    p.generate_json("s", "u", SCHEMA)
    assert waits == [7.0]
