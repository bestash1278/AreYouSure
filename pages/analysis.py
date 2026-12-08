"""S03 분석 결과 (05 UI/UX 설계서 5.3절): 개요·기술 스택·폴더 구조·주요 기능·파일 역할·분석 범위."""
import time
from collections import Counter

import pandas as pd
import streamlit as st

from database import repository as repo
from services.code_analyzer import file_tree_text
from services.project_service import retry_analysis
from ui.components import (
    EVIDENCE_REASON,
    EXCLUDE_REASON,
    analysis_badge,
    error_box,
    evidence_card,
    item_badge,
    to_kst,
)
from ui.context import current_project_id, get_ai, get_db
from utils.errors import MESSAGES, AppError

db = get_db()
pid = current_project_id()
if pid is None:
    st.info("분석 결과를 볼 프로젝트를 선택해 주세요.")
    if st.button("메인으로", key="to_main_empty"):
        st.switch_page("pages/main.py")
    st.stop()

aid = repo.latest_analysis_id(db, pid)
a = repo.get_analysis(db, aid) if aid else None
if a is None:
    st.warning("프로젝트를 찾을 수 없습니다.")
    if st.button("메인으로", key="to_main_missing"):
        st.switch_page("pages/main.py")
    st.stop()

# ---------- 헤더 ----------
st.title(a["display_name"])
st.markdown(
    f"{analysis_badge(a['status'])} · 브랜치 `{a['branch']}` · 커밋 `{a['commit_sha'][:7]}` · 분석 {to_kst(a['finished_at'] or a['started_at'])}"
    + (f" · 모델 `{a['ai_model']}`" if a["ai_model"] else "")
)
st.caption(f"[GitHub에서 보기]({a['github_url']}) · 전체 커밋 SHA {a['commit_sha']}")
timings = st.session_state.pop("last_timings", None)
if timings:
    with st.expander(f"처리 시간 (총 {sum(timings.values()):.1f}초)"):
        for name, sec in timings.items():
            st.text(f"{name}: {sec:.1f}초")


def nav_buttons() -> None:
    left, right = st.columns(2)
    if left.button("메인으로", key="to_main"):
        st.switch_page("pages/main.py")
    ready = a["status"] == "COMPLETED"
    if right.button("이 프로젝트로 면접 시작", type="primary", key="start_interview", disabled=not ready,
                    help=None if ready else MESSAGES["M-PRJ-02"]):
        st.switch_page("pages/interview_setup.py")


# ---------- 분석 실패 / 진행 중 ----------
if a["status"] == "RUNNING":
    st.info("분석이 진행 중입니다. 잠시 후 새로고침해 주세요.")
    nav_buttons()
    st.stop()

if a["status"] == "FAILED":
    exc = AppError(a["error_detail"] or "")
    exc.code = a["error_code"] or "M-NET-01"
    st.error(f"분석에 실패했습니다. {MESSAGES.get(exc.code, '')}")
    if a["error_detail"]:
        with st.expander("기술 상세"):
            st.text(f"{exc.code}: {a['error_detail']}")
    if a["analyzed_file_count"] and st.button("분석 다시 시도", type="primary", key="retry_analysis"):
        with st.status("저장된 파일로 AI 분석을 다시 수행합니다 (GitHub 요청 없음)", expanded=True) as status:
            t0 = time.perf_counter()
            try:
                retry_analysis(aid, db, get_ai())
            except AppError as err:
                status.update(label="다시 시도 실패", state="error")
                error_box(err)
                st.stop()
            status.update(label=f"완료 ({time.perf_counter() - t0:.1f}초)", state="complete")
        st.rerun()
    elif not a["analyzed_file_count"]:
        st.caption("저장된 수집 파일이 없어 다시 시도할 수 없습니다. 저장소를 다시 등록해 주세요.")
    nav_buttons()
    st.stop()

# ---------- 분석 완료 ----------
lang_by_path = {f["path"]: f["language"] for f in a["included_files"]}
lim = a["limitations"] or {}
stats = lim.get("evidence_stats", {})


def render_items(items: list[dict], kind: str) -> None:
    if not items:
        st.info("근거와 함께 확인된 항목이 없습니다.")
        return
    for i, item in enumerate(items):
        if kind == "tech":
            title = f"{item_badge(item['status'])} **{item['name']}** · {item.get('category', '')} · 확신도 {item.get('confidence', '')}"
        else:
            title = f"{item_badge(item['status'])} **{item['name']}** — {item.get('description', '')}"
        st.markdown(title)
        with st.expander(f"근거 {len(item['evidence'])}개" + (f" · 확인 불가 {len(item['invalid'])}개" if item["invalid"] else ""),
                         expanded=False):
            for ev in item["evidence"]:
                lines = repo.get_file_lines(db, aid, ev["file_path"], ev["start_line"], ev["end_line"])
                evidence_card(ev, a["commit_sha"], lang_by_path.get(ev["file_path"], ""), lines)
            if item["status"] == "판단 보류":
                st.caption("판단 보류 — AI가 제시한 근거를 분석 커밋의 실제 코드에서 확인하지 못했습니다.")
            for bad in item["invalid"]:
                ev = bad["evidence"]
                st.caption(f"확인 불가 근거: `{ev['file_path']}` L{ev['start_line']}–L{ev['end_line']} "
                           f"({EVIDENCE_REASON.get(bad['reason'], bad['reason'])})")


tabs = st.tabs(["개요", "기술 스택", "폴더 구조", "주요 기능", "파일 역할", "분석 범위"])

with tabs[0]:
    st.caption("AI 분석 결과")
    st.write(a["summary"] or "-")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("전체 파일", a["total_file_count"])
    c2.metric("분석 파일", a["analyzed_file_count"])
    c3.metric("제외 파일", len(a["excluded_files"]))
    total_ev = sum(stats.values())
    c4.metric("근거 확인", f"{stats.get('OK', 0)}/{total_ev}" if total_ev else "-")
    langs = Counter(f["language"] for f in a["included_files"])
    st.caption("언어 구성: " + ", ".join(f"{k} {v}" for k, v in langs.most_common()))

with tabs[1]:
    render_items(a["tech_stack"], "tech")

with tabs[2]:
    st.caption("분석에 사용한 파일 기준 (깊이 4단계까지)")
    st.code(file_tree_text([f["path"] for f in a["included_files"]]), language=None)

with tabs[3]:
    render_items(a["features"], "feature")

with tabs[4]:
    if a["file_roles"]:
        st.dataframe(pd.DataFrame([{"파일": r["file_path"], "역할": r["role"], "주요 클래스·함수": ", ".join(r.get("key_symbols", []))}
                                   for r in a["file_roles"]]), hide_index=True)
    else:
        st.info("파일 역할 분석 결과가 없습니다.")
    with st.expander(f"분석에 사용한 파일 전체 ({len(a['included_files'])}개)"):
        st.dataframe(pd.DataFrame([{"파일": f["path"], "언어": f["language"], "줄 수": f["line_count"]}
                                   for f in a["included_files"]]), hide_index=True)

with tabs[5]:
    provided = len(lim.get("provided_chunks", []))
    leftover = lim.get("leftover_chunk_count", 0)
    st.markdown(f"분석 파일 **{a['analyzed_file_count']} / {a['total_file_count']}**개 · "
                f"AI에 제공한 코드 조각 **{provided} / {provided + leftover}**개")
    if a["tree_truncated"]:
        st.warning(MESSAGES["M-AN-03"])
    for note in lim.get("notes", []):
        st.markdown(f"- {note}")
    if a["excluded_files"]:
        st.caption("제외 파일과 사유 (민감정보 의심 파일은 경로와 사유만 표시하며 내용은 보관하지 않습니다)")
        st.dataframe(pd.DataFrame([{"파일": f["path"], "사유": EXCLUDE_REASON.get(f["reason"], f["reason"]),
                                    "상세": f["detail"] or ""} for f in a["excluded_files"]]), hide_index=True)

nav_buttons()
