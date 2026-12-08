"""S02 프로젝트 등록 (05 UI/UX 설계서 5.2절).

버튼을 누르면 busy 상태로 한 번 다시 실행해 버튼을 비활성화한 뒤 처리한다(중복 실행 방지).
처리 중 단계와 단계별 소요 시간을 st.status로 보여준다.
"""
import time

import streamlit as st

from services.github_service import parse_repo_url
from services.project_service import register_and_analyze
from ui.components import error_box
from ui.context import get_ai, get_db, get_settings, set_current_project
from utils.errors import AppError, DuplicateProjectError, ExternalServiceError

STEPS = ["주소 확인", "저장소 접근", "분석 커밋 고정", "파일 수집·민감정보 검사", "수집 결과 저장", "AI 분석", "근거 검증·저장"]

st.title("프로젝트 등록")
busy = st.session_state.get("busy", False)
url = st.text_input("GitHub 저장소 주소", placeholder="https://github.com/owner/repo", key="repo_url", disabled=busy)
st.caption("예: https://github.com/owner/repo (공개 저장소만 지원)")
st.info("외부 AI로 전송하기 전에 .env·인증 키·빌드 산출물 등을 제외하고 민감정보를 검사합니다.")

clicked = st.button("등록 및 분석 시작", type="primary", disabled=busy or not (url or "").strip(), key="register_btn")
if clicked:
    try:
        parse_repo_url(url)  # 형식 오류는 API 호출 전에 안내 (M-URL-01)
    except AppError as exc:
        st.error(exc.user_message)
        st.stop()
    st.session_state["busy"] = True
    st.session_state["register_target"] = url.strip()
    st.session_state.pop("register_error", None)
    st.rerun()

# 이전 실행의 오류 표시와 다시 시도
err = st.session_state.get("register_error")
if err and not busy:
    exc, target = err
    if isinstance(exc, DuplicateProjectError):
        st.warning(exc.user_message)
        if st.button("분석 결과 보기", key="dup_view") and exc.project_id:
            set_current_project(exc.project_id)
            st.switch_page("pages/analysis.py")
    else:
        retry = isinstance(exc, ExternalServiceError)  # 네트워크·AI 혼잡만 다시 시도 제공
        if error_box(exc, retry_key="register_retry" if retry else None):
            st.session_state["busy"] = True
            st.session_state["register_target"] = target
            st.session_state.pop("register_error", None)
            st.rerun()

if busy and st.session_state.get("register_target"):
    target = st.session_state["register_target"]
    timings: dict[str, float] = {}
    state = {"step": None, "t": time.perf_counter()}
    with st.status("등록 및 분석을 시작합니다", expanded=True) as status:
        placeholder = st.empty()

        def on_step(step: str, detail: str) -> None:
            now = time.perf_counter()
            if step != state["step"]:
                if state["step"] is not None:
                    timings[state["step"]] = timings.get(state["step"], 0) + now - state["t"]
                state["step"], state["t"] = step, now
            lines = []
            for name in STEPS:
                if name in timings and name != step:
                    lines.append(f"✔ {name} ({timings[name]:.1f}초)")
                elif name == step:
                    lines.append(f"⟳ **{name}** {detail if detail != '진행' else ''}")
                else:
                    lines.append(f"○ {name}")
            placeholder.markdown("  \n".join(lines))
            status.update(label=f"{step} 중…")

        try:
            analysis_id = register_and_analyze(target, get_settings(), get_db(), get_ai(), on_step=on_step)
        except AppError as exc:
            status.update(label="등록·분석 실패", state="error")
            st.session_state["register_error"] = (exc, target)
            st.session_state["busy"] = False
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            status.update(label="등록·분석 실패", state="error")
            st.session_state["register_error"] = (ExternalServiceError(f"예상하지 못한 오류: {type(exc).__name__}"), target)
            st.session_state["busy"] = False
            st.rerun()
        if state["step"]:
            timings[state["step"]] = timings.get(state["step"], 0) + time.perf_counter() - state["t"]
        status.update(label=f"완료 — 총 {sum(timings.values()):.1f}초", state="complete")
    st.session_state["busy"] = False
    st.session_state["last_timings"] = timings
    st.session_state.pop("register_target", None)
    from database import repository as repo

    pid = repo.get_analysis(get_db(), analysis_id)["project_id"]
    set_current_project(pid)
    st.switch_page("pages/analysis.py")
