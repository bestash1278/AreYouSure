"""질문 문장 정규화와 중복 판정 (09 AI 프롬프트 설계서 5.1절, 08 API 명세서 4.4절)."""
from __future__ import annotations

import re

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_WS = re.compile(r"\s+")
DUPLICATE_THRESHOLD = 0.6  # 문자 3-gram 자카드 유사도 초기값


def normalize(text: str) -> str:
    """소문자화, 문장부호 제거, 공백 정리."""
    return _WS.sub(" ", _PUNCT.sub(" ", (text or "").lower())).strip()


def _trigrams(text: str) -> set[str]:
    t = normalize(text).replace(" ", "")
    if len(t) < 3:
        return {t} if t else set()
    return {t[i:i + 3] for i in range(len(t) - 2)}


def similarity(a: str, b: str) -> float:
    ta, tb = _trigrams(a), _trigrams(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def is_duplicate(candidate: str, existing: list[str], threshold: float = DUPLICATE_THRESHOLD) -> bool:
    norm = normalize(candidate)
    for other in existing:
        if norm == normalize(other) or similarity(candidate, other) >= threshold:
            return True
    return False
