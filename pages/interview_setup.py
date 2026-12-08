"""S04 면접 설정 (05 UI/UX 설계서 5.4절): 유형·난이도·전체 질문 수·꼬리질문."""
import time

import streamlit as st

from database import repository as repo
from services.interview_service import start_interview
from services.question_service import DIFFICULTIES, INTERVIEW_TYPES, QUESTION_COUNTS, InterviewSettings
from ui.components import error_box
from ui.context import current_project_id, get_ai, get_db, set_current_interview
from utils.errors import MESSAGES, AppError, ExternalServiceError, as_app_error

db = get_db()
pid = current_project_id()
if pid is None:
    st.info("면접을 진행할 프로젝트를 선택해 주세요.")
    if st.button("메인으로", key="to_main_empty"):
        st.switch_page("pages/main.py")
    st.stop()

aid = repo.latest_analysis_id(db, pid)
a = repo.get_analysis(db, aid) if aid else None
if a is None or a["status"] != "COMPLETED":
    st.warning(MESSAGES["M-PRJ-02"])
    if st.button("분석 결과로", key="to_analysis_not_ready"):
        st.switch_page("pages/analysis.py")
    st.stop()

busy = st.session_state.get("busy", False)
st.title("면접 설정")
st.markdown(f"**{a['display_name']}** · 브랜치 `{a['branch']}` · 커밋 `{a['commit_sha'][:7]}`")

itype = st.radio("면접 유형", list(INTERVIEW_TYPES), format_func=INTERVIEW_TYPES.get,
                 index=list(INTERVIEW_TYPES).index("COMPREHENSIVE"), key="setup_type", disabled=busy)
difficulty = st.radio("난이도", list(DIFFICULTIES), format_func=DIFFICULTIES.get, index=1, horizontal=True,
                      key="setup_difficulty", disabled=busy)
total = st.selectbox("전체 질문 수 (꼬리질문 포함)", QUESTION_COUNTS, index=1, key="setup_total", disabled=busy)
follow_up = st.toggle("꼬리질문 사용 — 답변에 따라 후속 질문을 생성합니다.", value=True, key="setup_follow_up", disabled=busy)

st.info(f"{INTERVIEW_TYPES[itype]} · {DIFFICULTIES[difficulty]} · 꼬리질문 포함 전체 {total}문항 "
        f"({'꼬리질문 사용' if follow_up else '기본 질문만'}). 평가와 모범 답변은 면접 종료 후 공개됩니다.")

left, right = st.columns(2)
if left.button("분석 결과로", key="to_analysis", disabled=busy):
    st.switch_page("pages/analysis.py")
if right.button("면접 시작", type="primary", key="start_btn", disabled=busy):
    st.session_state["busy"] = True
    st.session_state["setup_request"] = (itype, difficulty, total, follow_up)
    st.session_state.pop("setup_error", None)
    st.rerun()

err = st.session_state.get("setup_error")
if err and not busy:
    if error_box(err, retry_key="setup_retry" if isinstance(err, ExternalServiceError) else None):
        st.session_state["busy"] = True
        st.session_state.pop("setup_error", None)
        st.rerun()

if busy and st.session_state.get("setup_request"):
    itype, difficulty, total, follow_up = st.session_state["setup_request"]
    with st.status("질문을 준비하는 중", expanded=True) as status:
        st.write("프로젝트 코드에서 면접 유형에 맞는 부분을 고르고 기본 질문을 만들고 있습니다.")
        t0 = time.perf_counter()
        try:
            settings = InterviewSettings(itype, difficulty, int(total), bool(follow_up))
            interview_id = start_interview(db, get_ai(), pid, settings)
        except Exception as raw:  # noqa: BLE001 — 예상 밖 오류도 안내하고 처리 중 상태를 해제
            exc = as_app_error(raw)
            status.update(label="질문 준비 실패", state="error")
            st.session_state["setup_error"] = exc
            st.session_state["busy"] = False
            st.rerun()
        status.update(label=f"질문 준비 완료 ({time.perf_counter() - t0:.1f}초)", state="complete")
    st.session_state["busy"] = False
    st.session_state.pop("setup_request", None)
    set_current_interview(interview_id)
    st.switch_page("pages/interview_run.py")
