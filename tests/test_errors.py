"""8단계 14번: 오류 체계(06 문서 8절) — 모든 오류가 한국어 안내로 변환되고 DB 오류도 M-DB-01로 안내된다."""
import pytest

from utils import errors
from utils.errors import MESSAGES, AppError, ExternalServiceError, as_app_error


def all_error_classes():
    return [c for c in vars(errors).values() if isinstance(c, type) and issubclass(c, AppError) and c is not AppError]


@pytest.mark.parametrize("cls", all_error_classes(), ids=lambda c: c.__name__)
def test_every_error_has_korean_message(cls):
    assert cls.code in MESSAGES, f"{cls.__name__}의 메시지 코드 {cls.code}가 카탈로그에 없음"
    msg = cls("상세").user_message
    assert msg and any("가" <= ch <= "힣" for ch in msg) and "알 수 없는 오류" not in msg


def test_rate_limit_message_includes_reset_time():
    from datetime import datetime, timezone
    msg = errors.GitHubRateLimitError("한도", reset_at=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)).user_message
    assert "이후 다시 시도" in msg and "{reset}" not in msg


def test_unexpected_exception_becomes_user_message():
    err = as_app_error(KeyError("secret-value"))
    assert isinstance(err, ExternalServiceError) and err.user_message == MESSAGES["M-NET-01"]
    assert "secret-value" not in err.detail  # 예외 종류만 남기고 값은 남기지 않음
    known = errors.StorageError("x")
    assert as_app_error(known) is known


def test_answer_messages():
    assert errors.AnswerValidationError().user_message == MESSAGES["M-ANS-01"]
    assert errors.AnswerTooLongError().user_message == MESSAGES["M-ANS-02"]


def test_db_failure_becomes_storage_error(tmp_path):
    pytest.importorskip("sqlalchemy")
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from database.connection import Database
    db = Database(tmp_path / "e.db")
    with pytest.raises(errors.StorageError) as info:  # 존재하지 않는 테이블 → OperationalError → M-DB-01
        with db.session() as s:
            s.execute(text("SELECT * FROM no_such_table"))
    assert info.value.user_message == MESSAGES["M-DB-01"]
    with pytest.raises(IntegrityError):  # 제약 위반은 변환하지 않고 호출한 쪽이 의미를 판단
        with db.session() as s:
            s.execute(text("INSERT INTO project (id) VALUES (1)"))
    db.dispose()


def test_page_shows_message_when_processing_raises_unexpected_error(tmp_path, monkeypatch):
    """처리 중 예상 밖 예외가 나도 화면은 안내 메시지를 보이고 처리 중 상태를 해제한다."""
    pytest.importorskip("streamlit")
    from tests.test_integration import open_page
    from tests.test_ui_pages import seed, texts

    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "p.db"))
    monkeypatch.setenv("AI_PROVIDER", "mock")
    pid = seed(tmp_path / "p.db")

    def boom(*a, **k):
        raise RuntimeError("내부 오류 세부 정보")
    monkeypatch.setattr("services.interview_service.start_interview", boom)
    at = open_page("interview_setup", project_id=pid)
    at.button(key="start_btn").click().run()
    assert not at.exception and at.session_state["busy"] is False
    assert MESSAGES["M-NET-01"] in texts(at)
