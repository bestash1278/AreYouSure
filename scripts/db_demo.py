"""DB 저장·조회 실측 (8단계 6번). 화면(7번 항목) 전에 등록→저장→재실행 후 조회를 확인한다.

사용법 (프로젝트 폴더, 가상환경):
  python scripts/db_demo.py register https://github.com/bestash1278/That-s-Mine   등록·수집·분석·저장
  python scripts/db_demo.py list                                                  등록 프로젝트 목록
  python scripts/db_demo.py show <analysis_id>                                    저장된 분석 결과
  python scripts/db_demo.py retry <analysis_id>                                   저장된 파일로 분석만 재시도(GitHub 요청 없음)
DB 파일: .env의 DATABASE_PATH (기본 data/app.db, Git 제외). 코드 원문과 키 값은 출력하지 않는다.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import load_settings  # noqa: E402
from database import repository as repo  # noqa: E402
from database.connection import Database  # noqa: E402
from services.ai_service import AIService, create_provider  # noqa: E402
from services.project_service import register_and_analyze, retry_analysis  # noqa: E402
from utils.errors import AppError, DuplicateProjectError  # noqa: E402


def show(db: Database, analysis_id: int) -> None:
    a = repo.get_analysis(db, analysis_id)
    if a is None:
        print(f"분석 {analysis_id}이(가) 없습니다.")
        return
    print(f"[분석 {a['analysis_id']}] {a['display_name']} {a['branch']}@{a['commit_sha'][:7]} — 상태 {a['status']}"
          + (f" ({a['error_code']}: {a['error_detail']})" if a["error_code"] else ""))
    print(f"  파일: 전체 {a['total_file_count']} / 분석 {a['analyzed_file_count']} / 제외 {len(a['excluded_files'])}, 모델 {a['ai_model']}")
    if a["summary"]:
        print(f"  개요: {a['summary'][:150]}")
    for t in a["tech_stack"]:
        print(f"  기술 [{t['status']}] {t['name']}")
    for f in a["features"]:
        extra = f"  무효 근거: {[x['reason'] for x in f['invalid']]}" if f["invalid"] else ""
        print(f"  기능 [{f['status']}] {f['name']}{extra}")
    stats = a["limitations"].get("evidence_stats", {})
    if stats:
        total = sum(stats.values())
        print(f"  근거 대조: {stats.get('OK', 0)}/{total} 유효 {dict(stats)}")


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("register", "list", "show", "retry"):
        print(__doc__)
        return 2
    s = load_settings()
    db = Database(s.database_path)
    recovered = repo.recover_stale_states(db)
    if any(recovered.values()):
        print(f"이전 실행에서 중단된 작업 정리: {recovered}")
    cmd = sys.argv[1]
    try:
        if cmd == "list":
            rows = repo.list_projects(db)
            print(f"DB: {s.database_path}\n등록 프로젝트 {len(rows)}개")
            for r in rows:
                print(f"  프로젝트 {r['project_id']} / 분석 {r['analysis_id']}  {r['display_name']}  {r['status']}  {r['created_at']:%Y-%m-%d %H:%M} (UTC)")
            return 0
        if len(sys.argv) != 3:
            print(__doc__)
            return 2
        ai = AIService(create_provider(s), prompt_version=s.prompt_version, timeout_s=s.limits.ai_timeout_s)
        started = time.perf_counter()
        last = {"step": ""}

        def on_step(step: str, status: str) -> None:
            if step != last["step"]:
                print(f"  · {step}")
                last["step"] = step

        if cmd == "register":
            analysis_id = register_and_analyze(sys.argv[2], s, db, ai, on_step=on_step)
        elif cmd == "retry":
            analysis_id = retry_analysis(int(sys.argv[2]), db, ai, on_step=on_step)
        else:
            analysis_id = int(sys.argv[2])
        if cmd != "show":
            print(f"  완료 {time.perf_counter() - started:.1f}초")
        show(db, analysis_id)
        return 0
    except DuplicateProjectError as exc:
        print(f"[{exc.code}] {exc.user_message} 프로젝트 {exc.project_id} — `python scripts/db_demo.py list`로 확인하세요.")
        return 1
    except AppError as exc:
        print(f"[오류 {exc.code}] {exc.user_message}\n  상세: {exc.detail}")
        print("  분석이 실패해도 수집 파일은 저장됩니다. `list`로 분석 번호를 확인한 뒤 `retry <번호>`로 다시 시도하세요.")
        return 1
    finally:
        db.dispose()


if __name__ == "__main__":
    sys.exit(main())
