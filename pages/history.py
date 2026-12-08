"""S07 면접 기록 (05 UI/UX 설계서 5.7절): 프로젝트별 과거 면접 목록과 [보기] → S06 조회 모드. AI·GitHub 호출 없음."""
import streamlit as st

from database import repository as repo
from services.question_service import DIFFICULTIES, INTERVIEW_TYPES
from ui.components import INTERVIEW_STATUS, interview_score_text, to_kst
from ui.context import current_project_id, get_db, set_current_interview
from utils.errors import StorageError

st.title("면접 기록")

try:
    db = get_db()
    projects = repo.list_projects(db)
    names = {p["project_id"]: p["display_name"] for p in projects}
    options = [None] + list(names)
    pid = current_project_id()  # S06 등에서 진입하면 해당 프로젝트로 시작
    default = options.index(pid) if pid in names else 0
    selected = st.selectbox("프로젝트", options, index=default, format_func=lambda v: "전체" if v is None else names[v],
                            key="history_project")
    rows = repo.list_interviews(db, selected)
except Exception as exc:  # noqa: BLE001 — DB 접근 실패는 M-DB-01로 안내
    st.error(StorageError(str(exc)).user_message)
    st.stop()

if not rows:
    if selected is None:
        st.info("아직 진행한 면접이 없습니다.")
        if st.button("새 면접 시작", type="primary", key="empty_new"):
            st.switch_page("pages/register.py")
    else:
        st.info("선택한 프로젝트의 면접 기록이 없습니다.")
else:
    head = st.columns([2.2, 2.5, 1.8, 1.2, 0.9, 1.3, 1, 1])
    for col, title in zip(head, ["일시", "저장소", "유형", "난이도", "문항", "상태", "점수", ""]):
        col.markdown(f"**{title}**")
    for r in rows:
        c = st.columns([2.2, 2.5, 1.8, 1.2, 0.9, 1.3, 1, 1])
        c[0].write(to_kst(r["started_at"]))
        c[1].write(r["display_name"])
        c[2].write(INTERVIEW_TYPES.get(r["type"], r["type"]))
        c[3].write(DIFFICULTIES.get(r["difficulty"], r["difficulty"]))
        c[4].write(str(r["total_questions"]))
        c[5].write(INTERVIEW_STATUS.get(r["status"], r["status"]))
        c[6].write(interview_score_text(r))
        if c[7].button("보기", key=f"view_iv_{r['interview_id']}"):
            set_current_interview(r["interview_id"])
            st.switch_page("pages/result.py")

if st.button("메인으로", key="to_main"):
    st.switch_page("pages/main.py")
