"""S06 면접 결과 (05 UI/UX 설계서 5.6절) — 진행 직후와 조회 모드 공용.

저장된 결과만 읽는다. AI는 [평가 다시 시도]/[총평 다시 생성]을 눌렀을 때만 호출한다.
점수·판정은 면접 종료 후에만 표시한다(미완료 면접은 질문과 답변만).
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from database import repository as repo
from services.evaluation_service import evaluate_interview
from services.question_service import DIFFICULTIES, INTERVIEW_TYPES
from services.scoring import CRITERIA_LABEL, VERDICT_LABEL, WEIGHTS
from ui.components import error_box, evaluation_card, to_kst, verdict_badge
from ui.context import current_interview_id, get_ai, get_db, set_current_project
from utils.errors import AppError, as_app_error

db = get_db()
iid = current_interview_id()
iv = repo.get_interview_detail(db, iid) if iid is not None else None
if iv is None:
    st.info("결과를 볼 면접을 선택해 주세요.")
    if st.button("메인으로", key="to_main_empty"):
        st.switch_page("pages/main.py")
    st.stop()

project = iv.analysis.project
asked = sorted((q for q in iv.questions if q.status == "ASKED"), key=lambda q: q.order_no)
busy = st.session_state.get("busy", False)

st.title("면접 결과")
st.markdown(f"**{project.owner}/{project.repo_name}** · {INTERVIEW_TYPES[iv.interview_type]} · {DIFFICULTIES[iv.difficulty]} · "
            f"{iv.total_questions}문항 · 분석 커밋 `{iv.analysis.commit_sha[:7]}` · {to_kst(iv.started_at)}")
st.info("학습용 피드백이며 코드 작성자·실제 기여도·채용 가능성을 판정하지 않습니다.")


def nav_buttons() -> None:
    c1, c2, c3 = st.columns(3)
    if c1.button("기록 보기", key="to_history", disabled=busy):
        set_current_project(project.id)  # 기록 화면은 이 프로젝트로 필터링해 시작
        st.switch_page("pages/history.py")
    if c2.button("같은 프로젝트로 새 면접", key="new_interview", disabled=busy):
        set_current_project(project.id)
        st.switch_page("pages/interview_setup.py")
    if c3.button("메인으로", key="to_main", disabled=busy):
        st.switch_page("pages/main.py")


# ---------- 미완료 면접: 질문과 답변만 ----------
if iv.status == "IN_PROGRESS":
    st.warning("미완료 면접입니다. 저장된 질문과 답변만 표시합니다.")
    for q in asked:
        with st.expander(f"문항 {q.order_no} · {'꼬리질문' if q.kind == 'FOLLOW_UP' else '기본 질문'}"):
            st.markdown(f"Q. {q.content}")
            st.write(q.answer.content if q.answer else "(답변 없음)")
    nav_buttons()
    st.stop()

# ---------- 평가 다시 시도 (실패 상태 또는 총평만 실패) ----------
failed_orders = [q.order_no for q in asked if q.answer and (q.answer.evaluation is None or q.answer.evaluation.status != "DONE")]
feedback = iv.final_feedback_json or {}
feedback_failed = iv.status == "COMPLETED" and bool(feedback.get("error"))
err = st.session_state.get("run_error")
if err is not None and not busy:
    error_box(err)

if iv.status in ("EVALUATION_FAILED", "EVALUATING"):
    st.warning("평가를 마치지 못한 문항이 있습니다: " + (", ".join(f"{n}번" for n in failed_orders) or "-")
               + ". 평가에 성공한 문항은 그대로 보관되며 실패한 문항만 다시 평가합니다.")
    if st.button("평가 다시 시도", type="primary", key="retry_eval", disabled=busy):
        st.session_state["busy"] = True
        st.session_state["evaluate_request"] = True
        st.session_state.pop("run_error", None)
        st.rerun()
elif feedback_failed:
    st.warning("총평을 생성하지 못했습니다. 점수와 문항별 결과는 정상입니다.")
    if st.button("총평 다시 생성", key="retry_feedback", disabled=busy):
        st.session_state["busy"] = True
        st.session_state["evaluate_request"] = True
        st.session_state.pop("run_error", None)
        st.rerun()

if busy and st.session_state.get("evaluate_request"):
    with st.status("답변을 코드와 대조해 평가하는 중", expanded=True) as status:
        try:
            report = evaluate_interview(db, get_ai(), iid, on_progress=lambda i, n: st.write(f"문항 {i} / {n} 평가 중"))
            status.update(label="평가 완료" if report.ok else f"평가 완료 — {report.failed}개 문항 실패",
                          state="complete" if report.ok else "error")
        except Exception as raw:  # noqa: BLE001 — 예상 밖 오류도 안내하고 처리 중 상태를 해제
            exc = as_app_error(raw)
            status.update(label="평가를 진행하지 못했습니다", state="error")
            st.session_state["run_error"] = exc
    st.session_state.pop("evaluate_request", None)
    st.session_state["busy"] = False
    st.rerun()

# ---------- 요약 ----------
counts = iv.verdict_counts_json
if iv.status == "COMPLETED" and counts is not None:
    left, right = st.columns([1, 3])
    if iv.total_score is not None:
        left.metric("종합 점수", f"{iv.total_score}점")
    else:
        left.metric("종합 점수", "-")
        left.caption("평가 가능 항목 없음")
    right.markdown(" · ".join(f"{VERDICT_LABEL[k]} {counts.get(k, 0)}" for k in VERDICT_LABEL))
    right.caption("판단 보류·평가 제외 항목은 점수 계산에서 제외되고, 남은 항목의 배점으로 다시 환산합니다.")

    # ---------- 항목별 점수 그래프 ----------
    scores = iv.criteria_scores_json or {}
    keys = list(CRITERIA_LABEL)
    labels = [CRITERIA_LABEL[k] for k in keys]
    assessed = [k for k in keys if scores.get(k) is not None]
    if assessed:
        fig = go.Figure(go.Bar(
            y=[CRITERIA_LABEL[k] for k in assessed], x=[scores[k] for k in assessed], orientation="h",
            text=[f"{scores[k]:.0f}" for k in assessed], textposition="outside",
            customdata=[[WEIGHTS[k]] for k in assessed],
            hovertemplate="%{y}: %{x:.0f}점 (배점 %{customdata[0]}점 기준 비율)<extra></extra>", marker_color="#2f6fdb"))
        for k in keys:
            if k not in assessed:  # 평가 제외 항목은 막대 없이 회색 라벨만
                fig.add_annotation(y=CRITERIA_LABEL[k], x=2, text="평가 제외", showarrow=False, xanchor="left",
                                   font=dict(color="#888888"))
        fig.update_layout(xaxis=dict(range=[0, 110], title="점수(0~100)"), yaxis=dict(categoryorder="array", categoryarray=labels[::-1]), height=300, margin=dict(l=10, r=10, t=10, b=10),
                          showlegend=False)
        fig.update_yaxes(type="category")
        st.plotly_chart(fig, width="stretch")
    else:
        st.info("평가 가능 항목 없음 — 판단 보류 문항만 있어 점수를 표시하지 않습니다.")
    st.caption("배점: " + " / ".join(f"{CRITERIA_LABEL[k]} {WEIGHTS[k]}" for k in keys)
               + " · 평가 제외 항목: " + (", ".join(CRITERIA_LABEL[k] for k in keys if k not in assessed) or "없음"))

    # ---------- 총평 ----------
    if feedback and not feedback.get("error"):
        st.subheader("총평")
        st.write(feedback.get("overall_feedback", ""))
        if feedback.get("strengths"):
            st.markdown("**잘 설명한 내용**\n" + "\n".join(f"- {s}" for s in feedback["strengths"]))
    elif feedback_failed:
        st.subheader("총평")
        st.caption("총평 생성 실패")

# ---------- 문항별 결과 ----------
st.subheader("문항별 결과")
a = repo.get_analysis(db, iv.analysis_id)
lang_by_path = {f["path"]: f["language"] for f in a["included_files"]}
for q in asked:
    ev = q.answer.evaluation if q.answer else None
    done = ev is not None and ev.status == "DONE"
    head = (f"Q{q.order_no} [{VERDICT_LABEL[ev.verdict] if done else '평가 실패'}]"
            + (f" {ev.question_score}점" if done and ev.question_score is not None else "") + f"  {q.content[:60]}")
    with st.expander(head, expanded=(iv.status == "COMPLETED" and len(asked) <= 3)):
        evaluation_card(q, iv.analysis.commit_sha, lang_by_path,
                        lambda path, s_, e_: repo.get_file_lines(db, iv.analysis_id, path, s_, e_))

# ---------- 취약 기술 및 복습 파일 ----------
topics = feedback.get("weak_topics") if feedback and not feedback.get("error") else None
if iv.status == "COMPLETED" and topics is not None:
    st.subheader("취약 기술 및 복습 파일")
    if topics:
        st.dataframe(pd.DataFrame([{
            "기술/개념": t["topic"], "관련 문항": ", ".join(f"Q{o}" for o in t["related_question_orders"]),
            "복습 위치": ", ".join(f"{loc['file_path']} L{loc['start_line']}–L{loc['end_line']}" for loc in t["review_locations"]) or "-",
            "복습 방법": t["advice"]} for t in topics]), hide_index=True)
    else:
        st.info("뚜렷한 취약 기술이 확인되지 않았습니다.")

nav_buttons()
