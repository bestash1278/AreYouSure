"""S01 메인 (05 UI/UX 설계서 5.1절): 새 면접 시작, 등록 프로젝트, 최근 면접 기록."""
import streamlit as st

from database import repository as repo
from services.question_service import DIFFICULTIES, INTERVIEW_TYPES
from ui.components import INTERVIEW_STATUS, analysis_badge, interview_score_text, to_kst
from ui.context import get_db, set_current_interview, set_current_project
from utils.errors import StorageError

st.title("내 프로젝트를 코드로 설명해 보세요")
st.caption("공개 GitHub 저장소를 분석해 실제 코드에 근거한 기술 면접을 진행합니다.")
if st.button("➕ 새 면접 시작", type="primary", key="new_interview"):
    st.switch_page("pages/register.py")

try:
    db = get_db()
    with st.spinner("목록을 불러오는 중"):
        projects = repo.list_projects(db)
        interviews = repo.list_interviews(db, limit=5)
except Exception as exc:  # noqa: BLE001 — DB 접근 실패는 M-DB-01로 안내
    st.error(StorageError(str(exc)).user_message)
    st.stop()

st.subheader("등록 프로젝트")
if not projects:
    st.info("아직 등록한 프로젝트가 없습니다. 공개 GitHub 저장소를 등록해 보세요.")
    if st.button("프로젝트 등록", key="empty_register"):
        st.switch_page("pages/register.py")
for p in projects:
    with st.container(border=True):
        left, mid, right = st.columns([5, 1.2, 1.2])
        left.markdown(f"**{p['display_name']}** · `{p['branch']}@{p['commit_sha'][:7]}` · {analysis_badge(p['status'])}")
        left.caption(f"등록 {to_kst(p['created_at'])}")
        if mid.button("분석 보기", key=f"view_{p['project_id']}"):
            set_current_project(p["project_id"])
            st.switch_page("pages/analysis.py")
        if right.button("면접 시작", key=f"start_{p['project_id']}", disabled=p["status"] != "COMPLETED",
                        help=None if p["status"] == "COMPLETED" else "분석이 완료된 프로젝트만 면접을 시작할 수 있습니다."):
            set_current_project(p["project_id"])
            st.switch_page("pages/interview_setup.py")

head, more = st.columns([5, 1])
head.subheader("최근 면접 기록")
if more.button("전체 기록", key="all_history"):
    st.switch_page("pages/history.py")
if not interviews:
    st.info("아직 진행한 면접이 없습니다.")
else:
    for iv in interviews:
        left, right = st.columns([6, 1])
        left.markdown(f"{to_kst(iv['started_at'])} · **{iv['display_name']}** · {INTERVIEW_TYPES.get(iv['type'], iv['type'])} · "
                      f"{DIFFICULTIES.get(iv['difficulty'], iv['difficulty'])} · {iv['total_questions']}문항 · "
                      f"{INTERVIEW_STATUS.get(iv['status'], iv['status'])} · {interview_score_text(iv)}")
        if right.button("결과 보기", key=f"recent_{iv['interview_id']}"):
            set_current_interview(iv["interview_id"])
            st.switch_page("pages/result.py")
