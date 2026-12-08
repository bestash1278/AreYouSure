"""공개 저장소 수집 → AI 프로젝트 분석 → 근거 대조 → 관련 코드 검색 실측 (8단계 5번).

실행: python scripts/analyze_repo.py https://github.com/bestash1278/That-s-Mine
- GitHub 요청(파일 수 + 3회)과 Gemini 요청 1~2회를 사용한다.
- 코드 원문과 키 값은 출력하지 않는다. 경로·라인·판정만 출력한다.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import load_settings  # noqa: E402
from services.ai_service import AIService, CallBudget, create_provider  # noqa: E402
from services.code_analyzer import split_chunks  # noqa: E402
from services.code_retriever import RetrieverIndex  # noqa: E402
from services.project_service import analyze_project, collect_repository_files  # noqa: E402
from utils.errors import AppError  # noqa: E402

DEMO_QUERIES = ["AuthController login JWT token", "FoundItemController 습득물 등록 save", "SecurityConfig filterChain"]


def main() -> int:
    if len(sys.argv) != 2:
        print("사용법: python scripts/analyze_repo.py <GitHub 저장소 주소>")
        return 2
    s = load_settings()
    print(f"모델: {s.ai_model} / 사고 수준: {s.thinking_level or '기본값'}")
    t0 = time.perf_counter()
    try:
        print("· 수집 중 (GitHub)...")
        col = collect_repository_files(sys.argv[1], s)
        t1 = time.perf_counter()
        print(f"  {col.repo.full_name} @ {col.commit.sha[:7]} — 수집 {len(col.files)}개, {t1 - t0:.1f}초")
        print("· AI 분석 중 (Gemini)...")
        ai = AIService(create_provider(s), prompt_version=s.prompt_version, timeout_s=s.limits.ai_timeout_s)
        out = analyze_project(col, ai, budget=CallBudget(limit=2))
        t2 = time.perf_counter()
    except AppError as exc:
        print(f"\n[오류 {exc.code}] {exc.user_message}\n  상세: {exc.detail}")
        return 1

    m = out.ai_meta
    total_chunks = out.leftover_chunk_count + len(out.provided_chunks)
    print(f"  응답 {m.latency_ms} ms, 시도 {m.attempts}회, 토큰 입력 {m.input_tokens}·출력 {m.output_tokens}, 분석 {t2 - t1:.1f}초")
    print(f"  AI에 제공한 코드 조각 {len(out.provided_chunks)}/{total_chunks}개 ({out.code_chars:,}자)")

    print(f"\n[개요] {out.summary}")
    print("\n[기술 스택]")
    for t in out.tech_stack:
        loc = ", ".join(f"{e.file_path} L{e.start_line}-{e.end_line}" for e in t.evidence[:2])
        bad = f"  (무효 근거: {', '.join(t.invalid_reasons)})" if t.invalid_reasons else ""
        print(f"  [{t.status}] {t.name} ({t.detail['category']}, {t.detail['confidence']})  {loc}{bad}")
    print("\n[주요 기능]")
    for f in out.features:
        loc = ", ".join(f"{e.file_path} L{e.start_line}-{e.end_line}" for e in f.evidence[:2])
        bad = f"  (무효 근거: {', '.join(f.invalid_reasons)})" if f.invalid_reasons else ""
        print(f"  [{f.status}] {f.name}: {f.detail['description'][:60]}  {loc}{bad}")
    print(f"\n[파일 역할] {len(out.file_roles)}개")
    for r in out.file_roles[:8]:
        print(f"  {r['file_path']}: {r['role'][:50]}")
    print("\n[분석 제한]")
    for n in out.unanalyzed_notes:
        print(f"  - {n}")

    total = sum(out.evidence_stats.values())
    ok = out.evidence_stats.get("OK", 0)
    print(f"\n[근거 대조] 전체 {total}개 중 유효 {ok}개" + (f" ({ok / total:.0%})" if total else ""))
    for reason, cnt in sorted(out.evidence_stats.items()):
        if reason != "OK":
            print(f"  {reason}: {cnt}")

    print("\n[관련 코드 검색 예시] (전체 조각 대상, 상위 3개)")
    index = RetrieverIndex([c for d in out.docs for c in split_chunks(d)])
    for q in DEMO_QUERIES:
        hits = index.search(q, k=3)
        shown = "; ".join(f"{h.chunk.path.split('/')[-1]} L{h.chunk.start}-{h.chunk.end} ({h.score:.0f})" for h in hits) or "결과 없음"
        print(f"  '{q}' → {shown}")
    print(f"\n총 소요 {time.perf_counter() - t0:.1f}초")
    return 0


if __name__ == "__main__":
    sys.exit(main())
