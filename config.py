"""환경변수와 처리 한도 설정 (06 시스템 아키텍처 설계서 10·11절).

우선순위: 운영체제 환경변수 > 프로젝트 루트의 .env > 기본값.
API 키·토큰은 repr에 노출하지 않으며 로그·화면에 출력하지 않는다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

ROOT_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Limits:
    """비용·입력량 제한 초기값 (06 문서 7.1절, 10절). 실제 API 한도 확인 후 조정."""

    max_files: int = 150
    max_files_without_token: int = 50
    max_file_bytes: int = 100_000
    max_total_bytes: int = 2_000_000
    max_answer_chars: int = 3_000
    github_connect_timeout: float = 10.0
    github_read_timeout: float = 30.0
    github_max_retries: int = 2
    ai_timeout_s: int = 120


@dataclass(frozen=True)
class Settings:
    ai_provider: str = "gemini"
    gemini_api_key: str = field(default="", repr=False)
    ai_model: str = ""
    github_token: str = field(default="", repr=False)
    database_path: Path = ROOT_DIR / "data" / "app.db"
    prompt_version: str = "v1.1"
    log_level: str = "INFO"
    thinking_level: str = "low"  # Gemini 사고 수준(minimal/low/medium/high). 빈 값이면 모델 기본값
    limits: Limits = field(default_factory=Limits)

    @property
    def has_github_token(self) -> bool:
        return bool(self.github_token)

    @property
    def effective_max_files(self) -> int:
        """토큰이 없으면 GitHub 비인증 한도(시간당 60회)를 고려해 수집 파일 수를 줄인다."""
        if self.has_github_token:
            return self.limits.max_files
        return min(self.limits.max_files, self.limits.max_files_without_token)


def load_settings(env_file: Path | None = None) -> Settings:
    env_path = env_file if env_file is not None else ROOT_DIR / ".env"
    file_values = dotenv_values(env_path) if env_path.exists() else {}

    def get(key: str, default: str = "") -> str:
        value = os.environ.get(key)
        if value is None or value == "":
            value = file_values.get(key) or ""
        value = value.strip()
        return value if value else default

    db_path = Path(get("DATABASE_PATH", "data/app.db"))
    if not db_path.is_absolute():
        db_path = ROOT_DIR / db_path

    return Settings(
        ai_provider=get("AI_PROVIDER", "gemini").lower(),
        gemini_api_key=get("GEMINI_API_KEY"),
        ai_model=get("AI_MODEL"),
        github_token=get("GITHUB_TOKEN"),
        database_path=db_path,
        prompt_version=get("PROMPT_VERSION", "v1.1"),
        log_level=get("LOG_LEVEL", "INFO").upper(),
        thinking_level=get("AI_THINKING_LEVEL", "low").lower() if get("AI_THINKING_LEVEL", "low").lower() != "default" else "",
    )
