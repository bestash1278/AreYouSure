"""Pydantic 모델 → 제공자용 JSON Schema 변환.

Gemini 구조화 출력은 JSON Schema의 일부 키워드만 지원하고 나머지는 무시한다
(공식 문서, 2026-11-30 확인). Pydantic이 만드는 $defs/$ref는 펼치고,
Optional(anyOf [X, null])은 "type": [X, "null"] 형태로 바꾸며, 지원 목록 밖의 키워드는 제거한다.
변환으로 빠지는 제약(문자열 길이 등)은 응답 후 Pydantic 검증으로 보완한다.
"""
from __future__ import annotations

import copy
from typing import Any

from pydantic import BaseModel

SUPPORTED_KEYS = {
    "type", "title", "description", "properties", "required", "additionalProperties",
    "enum", "format", "minimum", "maximum", "items", "prefixItems", "minItems", "maxItems",
}
SUPPORTED_FORMATS = {"date-time", "date", "time"}


def to_provider_schema(model: type[BaseModel]) -> dict[str, Any]:
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})
    return _convert(raw, defs, depth=0)


def _resolve(node: dict, defs: dict) -> dict:
    ref = node.get("$ref")
    if ref and ref.startswith("#/$defs/"):
        name = ref.split("/")[-1]
        merged = copy.deepcopy(defs[name])
        for key, value in node.items():  # $ref 옆의 description 등 유지
            if key != "$ref":
                merged.setdefault(key, value)
        return merged
    return node


def _convert(node: Any, defs: dict, depth: int) -> Any:
    if depth > 30:
        raise ValueError("스키마 중첩이 너무 깊습니다.")
    if not isinstance(node, dict):
        return node
    node = _resolve(node, defs)

    # Optional[X] → anyOf [X, {"type": "null"}]
    for key in ("anyOf", "oneOf"):
        if key in node:
            options = [_resolve(o, defs) for o in node[key]]
            non_null = [o for o in options if o.get("type") != "null"]
            has_null = len(non_null) != len(options)
            if len(non_null) == 1:
                base = {k: v for k, v in node.items() if k != key}
                inner = _convert(non_null[0], defs, depth + 1)
                merged = {**inner, **{k: v for k, v in base.items() if k in SUPPORTED_KEYS and k != "title"}}
                if has_null:
                    t = merged.get("type")
                    merged["type"] = [*t, "null"] if isinstance(t, list) else [t, "null"]
                return merged
            raise ValueError("두 가지 이상 타입의 조합은 지원하지 않습니다.")

    out: dict[str, Any] = {}
    for key, value in node.items():
        if key not in SUPPORTED_KEYS:
            continue
        if key == "properties":
            out[key] = {name: _convert(sub, defs, depth + 1) for name, sub in value.items()}
        elif key == "items":
            out[key] = _convert(value, defs, depth + 1)
        elif key == "prefixItems":
            out[key] = [_convert(v, defs, depth + 1) for v in value]
        elif key == "additionalProperties":
            out[key] = value if isinstance(value, bool) else _convert(value, defs, depth + 1)
        elif key == "format" and value not in SUPPORTED_FORMATS:
            continue
        elif key == "title":
            continue  # 모델·필드 이름 제목은 생략 (스키마 크기 절감)
        else:
            out[key] = value
    if out.get("type") == "object" and "properties" in out:
        out.setdefault("required", list(out["properties"].keys()))
    return out
