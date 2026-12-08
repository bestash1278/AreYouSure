"""공개 저장소 수집 결과 확인용 스크립트 (8단계 2~3번 실측).

실행: python scripts/collect_repo.py https://github.com/bestash1278/That-s-Mine
- 파일 내용과 비밀값은 출력하지 않는다. 경로, 개수, 제외 사유만 출력한다.
- AI API는 호출하지 않는다. GitHub API만 호출한다.
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import load_settings  # noqa: E402
from services.project_service import collect_repository_files  # noqa: E402
from utils.errors import AppError, MESSAGES  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print("사용법: python scripts/collect_repo.py <GitHub 저장소 주소>")
        return 2
    settings = load_settings()
    print(f"GitHub 토큰: {'설정됨' if settings.has_github_token else '없음'} / 수집 상한: {settings.effective_max_files}개")
    started = time.perf_counter()
    last_step = {"name": ""}

    def on_step(step: str, status: str) -> None:
        if step != last_step["name"]:
            print(f"  · {step}")
            last_step["name"] = step
        # 진행 수(예: 25/148)는 25개마다와 마지막에만 출력한다.
        if "/" in status and status.split("/")[0].isdigit():
            done, total = status.split("/")
            if int(done) % 25 == 0 or done == total:
                print(f"      {status}")

    try:
        r = collect_repository_files(sys.argv[1], settings, on_step=on_step)
    except AppError as exc:
        print(f"\n[오류 {exc.code}] {exc.user_message}")
        print(f"  상세: {exc.detail}")
        return 1
    elapsed = time.perf_counter() - started

    print(f"\n저장소: {r.repo.full_name}  (기본 브랜치 {r.commit.branch})")
    print(f"분석 커밋: {r.commit.sha}")
    print(f"트리 파일 수: {r.total_file_count}  / 트리 잘림: {r.tree_truncated}")
    print(f"수집 파일: {len(r.files)}개, {sum(f.size for f in r.files):,} bytes, {sum(f.line_count for f in r.files):,}줄")
    print("언어별:", dict(Counter(f.language for f in r.files).most_common()))
    print("\n제외 사유별:", dict(Counter(e.reason for e in r.excluded).most_common()))
    for reason in ("SENSITIVE_PATH", "SENSITIVE_CONTENT", "TOO_LARGE", "DECODE_ERROR"):
        items = [e for e in r.excluded if e.reason == reason]
        for e in items[:15]:
            print(f"  [{reason}] {e.path}" + (f"  ({e.detail})" if e.detail else ""))
    print("\n수집 파일 (앞 30개):")
    for f in r.files[:30]:
        print(f"  {f.language:<11} {f.line_count:>5}줄  {f.path}")
    print(f"\nGitHub 요청 수: {r.github_requests} / 남은 한도: {r.rate_remaining} / 소요 {elapsed:.1f}초")
    for note in r.notes:
        print("안내:", MESSAGES.get(note, note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
