"""점수 계산 (06 시스템 아키텍처 설계서 6절). AI가 아니라 코드가 계산해 같은 입력에는 항상 같은 점수가 나온다.

- 문항 점수: 평가 가능한 항목만 합산해 round(Σscore / Σmax × 100). 평가 가능 항목이 없으면 None.
- 항목별 비율: 그 항목이 평가 가능한 문항들의 평균 score/max (0~1). 평가 가능한 문항이 없으면 None(평가 제외).
- 종합 점수: 평가 가능한 항목만으로 배점(가중치)을 재정규화한 round(Σ w×rate / Σ w × 100). 없으면 None.
- 판단 보류 문항은 모든 항목이 null이므로 위 계산에서 자동으로 제외된다.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping

from schemas.evaluation_schema import CRITERIA_MAX

WEIGHTS = CRITERIA_MAX  # 가중치는 배점과 같다(35/25/20/10/10)
CRITERIA_LABEL = {
    "code_understanding": "소스코드 이해도", "technical_accuracy": "기술적 정확성", "specificity": "답변 구체성",
    "problem_solving": "문제 해결 능력", "logic": "논리적 설명 능력",
}
VERDICT_LABEL = {"MATCH": "일치", "PARTIAL": "부분 일치", "MISMATCH": "불일치", "UNDETERMINED": "판단 보류"}


def _round(x: float) -> int:
    return math.floor(x + 0.5)  # 0.5는 올림(파이썬 round의 짝수 반올림을 쓰지 않음)


def question_score(scores: Mapping[str, int | None]) -> int | None:
    got = {k: v for k, v in scores.items() if v is not None}
    if not got:
        return None
    return _round(sum(got.values()) / sum(CRITERIA_MAX[k] for k in got) * 100)


def criteria_rates(all_scores: Iterable[Mapping[str, int | None]]) -> dict[str, float | None]:
    """항목별 평균 비율(0~1). 평가 가능한 문항이 하나도 없는 항목은 None."""
    rows = list(all_scores)
    rates: dict[str, float | None] = {}
    for c, mx in CRITERIA_MAX.items():
        vals = [r[c] / mx for r in rows if r.get(c) is not None]
        rates[c] = sum(vals) / len(vals) if vals else None
    return rates


def total_score(rates: Mapping[str, float | None]) -> int | None:
    avail = {c: r for c, r in rates.items() if r is not None}
    if not avail:
        return None
    return _round(sum(WEIGHTS[c] * r for c, r in avail.items()) / sum(WEIGHTS[c] for c in avail) * 100)


def verdict_counts(verdicts: Iterable[str | None]) -> dict[str, int]:
    counts = {k: 0 for k in VERDICT_LABEL}
    for v in verdicts:
        if v in counts:
            counts[v] += 1
    return counts
