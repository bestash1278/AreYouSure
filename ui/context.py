"""화면 공통 실행 환경: 설정, DB, AI 서비스 (06 문서 9절 — DB가 진실 공급원, session_state는 화면 캐시).

st.cache_resource로 프로세스당 한 번만 만든다. 비밀값이 든 객체는 화면에 출력하지 않는다.
"""
from __future__ import annotations

import streamlit as st

from config import Settings, load_settings
from database import repository as repo
from database.connection import Database
from services.ai_service import AIService, create_provider


def get_settings() -> Settings:
    return load_settings()


@st.cache_resource(show_spinner=False)
def _database(path: str) -> Database:
    db = Database(path)
    repo.recover_stale_states(db)  # 이전 실행에서 처리 중 종료된 작업 정리
    return db


def get_db() -> Database:
    return _database(str(get_settings().database_path))


def get_ai() -> AIService:
    """AI 서비스는 실제로 필요할 때만 만든다(키·모델 오류는 AIConfigError로 화면에 안내)."""
    s = get_settings()
    return AIService(create_provider(s), prompt_version=s.prompt_version, timeout_s=s.limits.ai_timeout_s)


# ---------- 화면 간 전달 값: session_state + URL 쿼리 파라미터 (새로고침 복원) ----------
def set_current_project(project_id: int) -> None:
    st.session_state["current_project_id"] = project_id


def current_project_id() -> int | None:
    raw = st.query_params.get("project_id")
    if raw is not None and str(raw).isdigit():
        st.session_state["current_project_id"] = int(raw)
        return int(raw)
    pid = st.session_state.get("current_project_id")
    if pid is not None:
        st.query_params["project_id"] = str(pid)
    return pid


def set_current_interview(interview_id: int) -> None:
    st.session_state["current_interview_id"] = interview_id


def current_interview_id() -> int | None:
    raw = st.query_params.get("interview_id")
    if raw is not None and str(raw).isdigit():
        st.session_state["current_interview_id"] = int(raw)
        return int(raw)
    iid = st.session_state.get("current_interview_id")
    if iid is not None:
        st.query_params["interview_id"] = str(iid)
    return iid
