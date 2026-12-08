"""개발 환경 점검 스크립트 (8단계 1번 항목 검증용).

실행: 프로젝트 폴더에서 가상환경을 활성화한 뒤
    python scripts/check_env.py

- 필요한 패키지의 설치 여부와 버전을 출력한다.
- .env 파일과 필수 변수의 "설정 여부"만 출력한다. 키 값은 절대 출력하지 않는다.
- .gitignore에 .env와 data/가 등록되어 있는지 확인한다.
- 외부 API는 호출하지 않는다.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = [  # (import 이름, 표시 이름)
    ("streamlit", "streamlit"),
    ("sqlalchemy", "SQLAlchemy"),
    ("requests", "requests"),
    ("pydantic", "pydantic"),
    ("pandas", "pandas"),
    ("plotly", "plotly"),
    ("dotenv", "python-dotenv"),
    ("pytest", "pytest"),
]
REQUIRED_ENV = ["AI_PROVIDER", "GEMINI_API_KEY", "AI_MODEL"]
OPTIONAL_ENV = ["GITHUB_TOKEN", "DATABASE_PATH", "PROMPT_VERSION", "LOG_LEVEL"]


def read_env(path: Path) -> dict[str, str]:
    """python-dotenv 없이도 동작하도록 단순 파싱한다."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def main() -> int:
    problems: list[str] = []
    print("== Python ==")
    print(f"  {sys.version.split()[0]}  ({sys.executable})")
    if sys.version_info < (3, 10):
        problems.append("Python 3.10 이상이 필요합니다.")
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    print(f"  가상환경 사용: {'예' if in_venv else '아니오'}")
    if not in_venv:
        problems.append("가상환경(.venv)이 활성화되어 있지 않습니다.")

    print("\n== 패키지 ==")
    for module, label in PACKAGES:
        try:
            mod = importlib.import_module(module)
            version = getattr(mod, "__version__", "버전 정보 없음")
            print(f"  [OK]   {label:<14} {version}")
        except Exception as exc:  # ImportError 외 초기화 오류도 표시
            print(f"  [없음] {label:<14} {type(exc).__name__}: {exc}")
            problems.append(f"{label} 설치 필요")

    print("\n== .env ==")
    env_path = ROOT / ".env"
    if not env_path.exists():
        print("  [없음] .env 파일 — .env.example을 복사해 만드세요.")
        problems.append(".env 파일 없음")
    else:
        values = read_env(env_path)
        for key in REQUIRED_ENV + OPTIONAL_ENV:
            is_set = bool(values.get(key))
            tag = "설정됨" if is_set else "비어 있음"
            need = "필수" if key in REQUIRED_ENV else "선택"
            print(f"  {key:<16} {tag} ({need})")  # 값은 출력하지 않는다
            if key in REQUIRED_ENV and not is_set:
                problems.append(f"{key} 값이 비어 있음")
        token = values.get("GITHUB_TOKEN", "")
        if token:
            # 값은 출력하지 않고 형식(접두사 종류)만 확인한다.
            if token.startswith("github_pat_"):
                kind = "fine-grained 토큰 형식"
            elif token.startswith(("ghp_", "gho_", "ghu_", "ghs_")):
                kind = "classic 토큰 형식"
            else:
                kind = "GitHub 토큰 형식이 아님 (github_pat_ 또는 ghp_로 시작해야 함)"
                problems.append("GITHUB_TOKEN 형식이 GitHub 토큰과 다름")
            if token != token.strip() or " " in token:
                problems.append("GITHUB_TOKEN에 공백이 포함됨")
            print(f"  GITHUB_TOKEN 형식: {kind}")
        provider = values.get("AI_PROVIDER", "")
        if provider and provider not in ("gemini", "mock"):
            problems.append("AI_PROVIDER는 gemini 또는 mock 이어야 합니다.")

    print("\n== .gitignore ==")
    gi_path = ROOT / ".gitignore"
    gi = gi_path.read_text(encoding="utf-8").splitlines() if gi_path.exists() else []
    for entry in (".env", "data/", "*.db", ".venv/"):
        ok = entry in gi
        print(f"  {'[OK]  ' if ok else '[누락]'} {entry}")
        if not ok:
            problems.append(f".gitignore에 {entry} 없음")

    print("\n== 결과 ==")
    if problems:
        for p in problems:
            print(f"  - {p}")
        print(f"  확인 필요 {len(problems)}건")
        return 1
    print("  모든 항목 정상")
    return 0


if __name__ == "__main__":
    sys.exit(main())
