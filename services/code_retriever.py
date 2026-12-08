"""키워드 기반 관련 코드 검색 (06 문서 4절: 파일명·경로·클래스·함수명·기술 키워드, 벡터 DB 미사용).

점수: 심볼(클래스·함수명) 일치 5점, 경로 토큰 일치 3점, 본문 식별자 일치 1점(토큰당 최대 3회).
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from services.code_analyzer import Chunk

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
STOPWORDS = {
    "public", "private", "protected", "static", "final", "class", "void", "return", "new", "import",
    "package", "this", "null", "true", "false", "if", "else", "for", "while", "try", "catch", "string",
    "int", "long", "boolean", "var", "let", "const", "function", "def", "self", "from", "the", "java",
    "src", "main", "com", "org", "py", "js", "jsx", "lang", "util", "throws", "extends", "implements",
}


def tokenize(text: str) -> list[str]:
    """식별자를 소문자 전체 + camelCase/snake_case 조각으로 나눈다."""
    out: list[str] = []
    for ident in _IDENT.findall(text):
        low = ident.lower()
        if len(low) > 2 and low not in STOPWORDS:
            out.append(low)
        for part in _CAMEL.findall(ident.replace("_", " ")):
            p = part.lower()
            if len(p) > 2 and p not in STOPWORDS and p != low:
                out.append(p)
    return out


@dataclass(frozen=True)
class SearchHit:
    chunk: Chunk
    score: float


class RetrieverIndex:
    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        self._symbol = [Counter(t for s in c.symbols for t in tokenize(s)) for c in chunks]
        self._path = [Counter(tokenize(c.path.replace("/", " ").replace(".", " "))) for c in chunks]
        self._body = [Counter(tokenize(c.text)) for c in chunks]
        self._by_id = {c.chunk_id: i for i, c in enumerate(chunks)}

    def search(self, query: str, k: int = 5, boost_ids: list[str] | None = None,
               exclude_ids: set[str] | None = None) -> list[SearchHit]:
        terms = set(tokenize(query))
        scores: list[tuple[float, int]] = []
        for i, c in enumerate(self.chunks):
            if exclude_ids and c.chunk_id in exclude_ids:
                continue
            score = 0.0
            for t in terms:
                score += 5 * min(self._symbol[i][t], 1)
                score += 3 * min(self._path[i][t], 1)
                score += min(self._body[i][t], 3)
            if boost_ids and c.chunk_id in boost_ids:
                score += 100  # 질문의 대상 조각은 항상 포함
            if score > 0:
                scores.append((score, i))
        scores.sort(key=lambda x: (-x[0], x[1]))
        return [SearchHit(self.chunks[i], s) for s, i in scores[:k]]

    def get(self, chunk_id: str) -> Chunk | None:
        i = self._by_id.get(chunk_id)
        return self.chunks[i] if i is not None else None
