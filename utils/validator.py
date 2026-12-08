"""AI가 제시한 근거를 분석 커밋의 실제 코드와 대조 (06 문서 4절, 08 문서 4.6절, 09 문서 3.1절).

검사 순서: 제공한 chunk인지 → 경로 일치 → 파일 존재 → 라인 범위 → 범위 길이(41줄) → chunk 범위 안 → 발췌 형식(20줄·2000자) → 코드 발췌 일치.
검증에 실패한 근거는 표시하지 않고, 유효 근거가 없는 판단은 '판단 보류'로 처리한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from schemas.common import Evidence

if TYPE_CHECKING:
    from services.code_analyzer import Chunk, SourceDoc

OK = "OK"
NOT_IN_PROVIDED_CHUNK = "NOT_IN_PROVIDED_CHUNK"
PATH_MISMATCH = "PATH_MISMATCH"
NOT_FOUND = "NOT_FOUND"
OUT_OF_RANGE = "OUT_OF_RANGE"
EXCERPT_MISMATCH = "EXCERPT_MISMATCH"
RANGE_TOO_LONG = "RANGE_TOO_LONG"
EXCERPT_TOO_LONG = "EXCERPT_TOO_LONG"
EMPTY_EXCERPT = "EMPTY_EXCERPT"
MAX_EVIDENCE_LINES = 41  # end_line - start_line ≤ 40
MAX_EXCERPT_LINES = 20
MAX_EXCERPT_CHARS = 2000

_WS = re.compile(r"\s+")


@dataclass(frozen=True)
class EvidenceCheck:
    evidence: Evidence
    valid: bool
    reason: str


class EvidenceSnapshot:
    """분석 커밋 기준 파일 내용과 이번 호출에 제공한 조각 목록."""

    def __init__(self, docs: list[SourceDoc], provided: list[Chunk]):
        self.lines_by_path = {d.path: d.lines for d in docs}
        self.chunks = {c.chunk_id: c for c in provided}

    def has_file(self, path: str) -> bool:
        return path in self.lines_by_path


def _norm(text: str) -> str:
    return _WS.sub(" ", text).strip()


def verify(ev: Evidence, snap: EvidenceSnapshot) -> EvidenceCheck:
    chunk = snap.chunks.get(ev.chunk_id)
    if chunk is None:
        return EvidenceCheck(ev, False, NOT_IN_PROVIDED_CHUNK)
    if ev.file_path != chunk.path:
        return EvidenceCheck(ev, False, PATH_MISMATCH)
    lines = snap.lines_by_path.get(ev.file_path)
    if lines is None:
        return EvidenceCheck(ev, False, NOT_FOUND)
    if not (1 <= ev.start_line <= ev.end_line <= len(lines)):
        return EvidenceCheck(ev, False, OUT_OF_RANGE)
    if ev.end_line - ev.start_line + 1 > MAX_EVIDENCE_LINES:
        return EvidenceCheck(ev, False, RANGE_TOO_LONG)
    if ev.start_line < chunk.start or ev.end_line > chunk.end:
        return EvidenceCheck(ev, False, NOT_IN_PROVIDED_CHUNK)
    if not ev.code_excerpt.strip():
        return EvidenceCheck(ev, False, EMPTY_EXCERPT)
    if len(ev.code_excerpt.splitlines()) > MAX_EXCERPT_LINES or len(ev.code_excerpt) > MAX_EXCERPT_CHARS:
        return EvidenceCheck(ev, False, EXCERPT_TOO_LONG)
    target = _norm(" ".join(lines[ev.start_line - 1:ev.end_line]))
    for raw in ev.code_excerpt.splitlines():
        piece = _norm(raw)
        if not piece or piece in ("...", "…"):
            continue  # 생략 표시는 비교하지 않음
        if piece not in target:
            return EvidenceCheck(ev, False, EXCERPT_MISMATCH)
    return EvidenceCheck(ev, True, OK)


def verify_all(items: list[Evidence], snap: EvidenceSnapshot) -> list[EvidenceCheck]:
    return [verify(ev, snap) for ev in items]
