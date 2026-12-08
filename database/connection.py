"""SQLite 연결과 세션 (07 데이터베이스 설계서 1절).

- 연결마다 PRAGMA foreign_keys=ON (SQLite 기본값은 꺼짐).
- Streamlit은 여러 스레드에서 실행될 수 있으므로 check_same_thread=False, 작업마다 세션을 새로 연다.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from utils.errors import StorageError


def utcnow() -> datetime:
    """UTC 기준 현재 시각(타임존 정보 없이 저장, 화면에서 Asia/Seoul로 변환)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def make_engine(db_path: Path | str) -> Engine:
    if str(db_path) == ":memory:":
        url = "sqlite://"
    else:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{path.as_posix()}"
    engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_conn, _record):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    return engine


class Database:
    def __init__(self, db_path: Path | str):
        from database.models import Base

        self.engine = make_engine(db_path)
        Base.metadata.create_all(self.engine)
        self._factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """작업 단위 세션. 예외가 나면 롤백한다."""
        s = self._factory()
        try:
            yield s
            s.commit()
        except IntegrityError:
            s.rollback()
            raise  # 제약 위반은 호출하는 쪽이 의미(중복 등)를 판단한다
        except SQLAlchemyError as exc:
            s.rollback()
            raise StorageError(f"{type(exc).__name__}: {str(exc)[:200]}") from None  # 06 문서 8.1절: DB 오류 → M-DB-01
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    def dispose(self) -> None:
        self.engine.dispose()
