"""AreYouSure? — GitHub 기반 AI 기술 면접 시스템 진입점.

실행: streamlit run app.py
화면 구성은 05 UI/UX 설계서를 따른다. 사이드바에는 메인·프로젝트 등록·면접 기록을 두고,
분석 결과 등 대상이 필요한 화면은 버튼으로만 진입한다.
"""
import streamlit as st

st.set_page_config(page_title="AreYouSure?", page_icon="🧐", layout="wide")

PAGES = {
    "main": st.Page("pages/main.py", title="메인", icon="🏠", default=True),
    "register": st.Page("pages/register.py", title="프로젝트 등록", icon="➕"),
    "analysis": st.Page("pages/analysis.py", title="분석 결과", icon="🔎"),
    "interview_setup": st.Page("pages/interview_setup.py", title="면접 설정", icon="⚙️"),
    "interview_run": st.Page("pages/interview_run.py", title="면접 진행", icon="💬"),
    "history": st.Page("pages/history.py", title="면접 기록", icon="🗂️"),
    "result": st.Page("pages/result.py", title="면접 결과", icon="📊"),
}
current = st.navigation(list(PAGES.values()), position="hidden")

with st.sidebar:
    st.markdown("### AreYouSure?")
    st.page_link(PAGES["main"], label="메인", icon="🏠", disabled=st.session_state.get("busy", False))
    st.page_link(PAGES["register"], label="프로젝트 등록", icon="➕", disabled=st.session_state.get("busy", False))
    st.page_link(PAGES["history"], label="면접 기록", icon="🗂️", disabled=st.session_state.get("busy", False))
    st.divider()
    st.caption("학습용 도구입니다. 코드 작성자·기여도·채용 가능성을 판정하지 않습니다.")

current.run()
