"""Gemini 모델별 응답 시간 비교 (모델 선택 근거 측정용).

실행: python scripts/bench_ai.py
      python scripts/bench_ai.py gemini-2.5-flash gemini-3.1-flash-lite   (모델 직접 지정)
- 각 모델에 check_ai.py와 같은 answer_evaluation 요청을 2회씩 보낸다(모델당 최대 2~4회 호출).
- 요청당 시간 제한 90초. 실패한 모델은 2회차를 건너뛴다(최악 약 4~5분). API 키는 출력하지 않는다.
- 무료 등급 일일 한도를 소모하므로 필요할 때만 실행한다.
"""
from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import load_settings  # noqa: E402
from schemas.evaluation_schema import AnswerEvaluationResult  # noqa: E402
from scripts.check_ai import VARIABLES  # noqa: E402
from services.ai_service import AIService, CallBudget, create_provider  # noqa: E402
from utils.errors import AppError  # noqa: E402

DEFAULT_CANDIDATES = ["gemini-2.5-flash", "gemini-3.1-flash-lite"]
RUNS = 2
TIMEOUT_S = 90


def main() -> int:
    base = load_settings()
    if base.ai_provider != "gemini" or not base.gemini_api_key:
        print("AI_PROVIDER=gemini 와 GEMINI_API_KEY가 필요합니다.")
        return 1
    models = sys.argv[1:] or [base.ai_model, *[m for m in DEFAULT_CANDIDATES if m != base.ai_model]]
    print(f"모델 {len(models)}개 × {RUNS}회, 요청당 제한 {TIMEOUT_S}초, 사고 수준 설정 {base.thinking_level or '기본값'}\n")
    rows = []
    for model in models:
        settings = replace(base, ai_model=model)
        for run in range(1, RUNS + 1):
            started = time.perf_counter()
            try:
                provider = create_provider(settings)
                svc = AIService(provider, prompt_version=settings.prompt_version, timeout_s=TIMEOUT_S)
                r = svc.run("answer_evaluation", VARIABLES, AnswerEvaluationResult, budget=CallBudget(limit=2))
                elapsed = time.perf_counter() - started
                status = f"성공 {r.data.verdict}"
                detail = (f"응답모델 {r.meta.model}, 시도 {r.meta.attempts}회, 토큰 {r.meta.input_tokens}/{r.meta.output_tokens}, "
                          f"사고 수준 {getattr(provider, 'thinking_level', '') or '기본값'}")
            except AppError as exc:
                elapsed = time.perf_counter() - started
                status, detail = f"실패 {exc.code}", exc.detail[:120]
            rows.append((model, run, elapsed, status))
            print(f"{model:<24} {run}회차 {elapsed:6.1f}초  {status:<14} {detail}")
            if status.startswith("실패"):
                break  # 실패한 모델은 반복하지 않아 대기 시간과 사용량을 줄인다
    print("\n== 요약 (성공한 요청 기준 평균) ==")
    for model in models:
        ok = [e for m, _, e, s in rows if m == model and s.startswith("성공")]
        avg = f"{sum(ok) / len(ok):.1f}초" if ok else "-"
        print(f"{model:<24} 성공 {len(ok)}/{RUNS}  평균 {avg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
