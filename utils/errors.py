"""예외 체계와 사용자 메시지 카탈로그 (06 문서 8.1절, 05 문서 7절).

화면은 예외의 code로 MESSAGES를 조회해 한국어 안내를 표시한다.
detail에는 디버깅용 정보만 넣고 비밀값·파일 내용은 넣지 않는다.
"""
from __future__ import annotations

from datetime import datetime

MESSAGES: dict[str, str] = {
    "M-URL-01": "올바른 GitHub 저장소 주소가 아닙니다. https://github.com/소유자/저장소 형식으로 입력해 주세요.",
    "M-GH-01": "저장소를 찾을 수 없습니다. 주소가 정확한지, 공개 저장소인지 확인해 주세요.",
    "M-GH-02": "GitHub 요청 한도를 초과했습니다. {reset} 이후 다시 시도해 주세요.",
    "M-GH-03": "저장소가 비어 있거나 기본 브랜치를 확인할 수 없습니다.",
    "M-GH-04": "GitHub 토큰이 유효하지 않거나 만료되었습니다. .env의 GITHUB_TOKEN을 확인하거나 비워 두세요.",
    "M-NET-01": "네트워크 또는 외부 서버 오류로 요청을 완료하지 못했습니다.",
    "M-AN-01": "일부 파일이 분석에서 제외되었습니다. 분석 범위 탭에서 사유를 확인하세요.",
    "M-AN-02": "분석 가능한 소스 파일이 없습니다. (지원 형식·크기 제한 확인)",
    "M-AN-03": "저장소 파일 목록이 너무 많아 일부만 확인했습니다.",
    "M-AI-01": "AI 서버가 응답하지 않거나 요청이 몰려 있습니다. 잠시 후 다시 시도해 주세요.",
    "M-AI-02": "AI 응답 형식이 올바르지 않아 처리하지 못했습니다.",
    "M-AI-03": "AI 설정(API 키 또는 모델명)이 올바르지 않습니다. .env 파일의 설정을 확인해 주세요.",
    "M-AI-04": "이번 면접의 AI 요청 한도에 도달했습니다.",
    "M-PRJ-01": "이미 등록된 저장소입니다.",
    "M-PRJ-02": "분석이 완료된 프로젝트만 면접을 시작할 수 있습니다.",
    "M-ANS-01": "답변을 입력해 주세요.",
    "M-ANS-02": "답변은 최대 3,000자까지 입력할 수 있습니다.",
    "M-DB-01": "저장된 데이터를 불러오지 못했습니다. 프로그램을 다시 실행해 주세요.",
}


class AppError(Exception):
    code = "M-NET-01"

    def __init__(self, detail: str = "", **kwargs):
        super().__init__(detail or self.code)
        self.detail = detail
        self.context = kwargs

    @property
    def user_message(self) -> str:
        template = MESSAGES.get(self.code, "알 수 없는 오류가 발생했습니다.")
        try:
            return template.format(**self.context)
        except (KeyError, IndexError):
            return template


class InvalidRepoUrlError(AppError):
    code = "M-URL-01"


class RepoNotFoundError(AppError):
    code = "M-GH-01"


class GitHubRateLimitError(AppError):
    code = "M-GH-02"

    def __init__(self, detail: str = "", reset_at: datetime | None = None):
        reset_text = reset_at.astimezone().strftime("%Y-%m-%d %H:%M") if reset_at else "잠시"
        super().__init__(detail, reset=reset_text)
        self.reset_at = reset_at


class GitHubAuthError(AppError):
    code = "M-GH-04"


class EmptyRepositoryError(AppError):
    code = "M-GH-03"


class ExternalServiceError(AppError):
    code = "M-NET-01"


class NoAnalyzableFileError(AppError):
    code = "M-AN-02"


class DuplicateProjectError(AppError):
    code = "M-PRJ-01"

    def __init__(self, detail: str = "", project_id: int | None = None):
        super().__init__(detail)
        self.project_id = project_id


class AIUnavailableError(ExternalServiceError):
    """AI 서버 혼잡(429/503)·응답 지연. 네트워크 오류(M-NET-01)와 구분해 안내한다."""
    code = "M-AI-01"


class AIConfigError(AppError):
    code = "M-AI-03"


class AIResponseFormatError(AppError):
    code = "M-AI-02"


class AIBudgetExceededError(AppError):
    code = "M-AI-04"


class AnalysisNotReadyError(AppError):
    code = "M-PRJ-02"


class AnswerValidationError(AppError):
    code = "M-ANS-01"


class AnswerTooLongError(AnswerValidationError):
    code = "M-ANS-02"


class StorageError(AppError):
    code = "M-DB-01"


def as_app_error(exc: BaseException) -> AppError:
    """예상하지 못한 예외도 한국어 안내(M-NET-01)로 바꿔 화면이 처리 중 상태에 멈추지 않게 한다. 상세에는 예외 종류만 남긴다."""
    if isinstance(exc, AppError):
        return exc
    return ExternalServiceError(f"예상하지 못한 오류: {type(exc).__name__}")
