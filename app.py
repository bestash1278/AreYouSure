"""AreYouSure? — GitHub 기반 AI 기술 면접 시스템 진입점.

실행: streamlit run app.py
화면 구성은 05 UI/UX 설계서를 따른다. 사이드바에는 메인·프로젝트 등록·면접 기록을 두고,
분석 결과 등 대상이 필요한 화면은 버튼으로만 진입한다.
"""
import streamlit as st

from ui.context import get_settings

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

# AI_PROVIDER=mock(데모 모드)이면 모든 화면 상단과 사이드바에 고정 안내를 띄운다(실제 평가로 오해하지 않도록).
DEMO_MODE = get_settings().ai_provider == "mock"
DEMO_BANNER = ("**데모 모드로 실행 중입니다.** 실제 AI 대신 규칙에 따라 만든 예시 응답을 사용하므로, "
               "분석·질문·평가 결과는 실제 이해도 평가가 아닙니다. 실제 AI를 쓰려면 `.env`에서 "
               "`AI_PROVIDER=gemini`와 API 키를 설정하세요.")

with st.sidebar:
    st.markdown("### AreYouSure?")
    if DEMO_MODE:
        st.warning("데모 모드 (예시 응답)", icon="🧪")
    st.page_link(PAGES["main"], label="메인", icon="🏠", disabled=st.session_state.get("busy", False))
    st.page_link(PAGES["register"], label="프로젝트 등록", icon="➕", disabled=st.session_state.get("busy", False))
    st.page_link(PAGES["history"], label="면접 기록", icon="🗂️", disabled=st.session_state.get("busy", False))
    st.divider()
    st.caption("학습용 도구입니다. 코드 작성자·기여도·채용 가능성을 판정하지 않습니다.")

if DEMO_MODE:
    st.warning(DEMO_BANNER, icon="🧪")

current.run()
