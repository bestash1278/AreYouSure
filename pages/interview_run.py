"""S05 면접 진행 (05 UI/UX 설계서 5.5절) — 현재 문항·진행률, 답변 제출, 꼬리질문, 새로고침 복원.

면접 중에는 판정·점수·모범 답변·꼬리질문 판단 사유를 표시하지 않는다. 평가 연결은 8단계 11번 항목.
제출 버튼은 busy 패턴(register 화면과 동일)으로 처리 중 비활성화하고, 문항별 submit_token으로 중복 저장을 막는다.
"""
import uuid

import streamlit as st

from config import Limits
from services.evaluation_service import evaluate_interview
from services.interview_service import advance_interview, get_progress, submit_answer
from services.question_service import DIFFICULTIES, INTERVIEW_TYPES
from ui.components import badge, error_box
from ui.context import current_interview_id, get_ai, get_db
from utils.errors import AnswerValidationError, AppError, as_app_error

MAX_ANSWER_CHARS = Limits().max_answer_chars

iid = current_interview_id()
if iid is None:
    st.info("진행할 면접을 선택해 주세요.")
    if st.button("메인으로", key="to_main_empty"):
        st.switch_page("pages/main.py")
    st.stop()

try:
    p = get_progress(get_db(), iid)
except AppError as exc:
    st.error(exc.user_message)
    st.stop()

head, out = st.columns([5, 1])
head.markdown(f"**{p.display_name}** · {INTERVIEW_TYPES[p.interview_type]} · {DIFFICULTIES[p.difficulty]}")
if out.button("면접 나가기", key="leave"):
    st.session_state["confirm_leave"] = True
if st.session_state.get("confirm_leave"):
    st.warning("면접을 나가면 이 면접은 '미완료'로 남습니다. 저장된 답변은 유지됩니다.")
    c1, c2 = st.columns(2)
    if c1.button("나가기", key="leave_yes"):
        st.session_state.pop("confirm_leave", None)
        st.switch_page("pages/main.py")
    if c2.button("계속 진행", key="leave_no"):
        st.session_state.pop("confirm_leave", None)
        st.rerun()

def evaluation_section(p) -> None:
    """마지막 문항 제출 직후 평가를 자동으로 시작하고(면접당 1회), 끝나면 결과 화면(S06)으로 이동한다 (06 문서 5.4절)."""
    busy = st.session_state.get("busy", False)
    if p.status != "IN_PROGRESS":  # 이미 평가를 거친 면접 → 결과 화면에서 확인·재시도
        st.switch_page("pages/result.py")
    if not busy and not st.session_state.get(f"eval_started_{iid}"):
        st.session_state[f"eval_started_{iid}"] = True  # 자동 시작은 면접당 한 번(실패 시 무한 반복 방지)
        st.session_state["busy"] = True
        st.session_state["evaluate_request"] = True
        st.rerun()
    if busy and st.session_state.get("evaluate_request"):
        with st.status("답변을 코드와 대조해 평가하는 중", expanded=True) as status:
            try:
                report = evaluate_interview(get_db(), get_ai(), iid, on_progress=lambda i, n: st.write(f"문항 {i} / {n} 평가 중"))
                status.update(label="평가 완료" if report.ok else f"평가 완료 — {report.failed}개 문항 실패",
                              state="complete" if report.ok else "error")
            except Exception as raw:  # noqa: BLE001
                exc = as_app_error(raw)
                status.update(label="평가를 시작하지 못했습니다", state="error")
                st.session_state["run_error"] = exc
        st.session_state.pop("evaluate_request", None)
        st.session_state["busy"] = False
        if get_progress(get_db(), iid).status != "IN_PROGRESS":
            st.switch_page("pages/result.py")
        st.rerun()
    err = st.session_state.get("run_error")
    if err is not None and not busy:
        error_box(err)
        if st.button("평가 다시 시도", type="primary", key="retry_eval", disabled=busy):
            st.session_state["busy"] = True
            st.session_state["evaluate_request"] = True
            st.session_state.pop("run_error", None)
            st.rerun()
    else:
        st.info("면접이 종료되었습니다. 답변을 평가하고 있습니다.")


if p.status in ("EVALUATING", "EVALUATION_FAILED", "COMPLETED") or p.all_answered:
    evaluation_section(p)
    st.stop()

st.markdown(f"**문항 {p.current_no} / {p.total}**")
st.progress(p.percent)

q = p.question
if q is None:
    st.warning("출제된 질문이 없습니다.")
    st.stop()

if q["kind"] == "FOLLOW_UP":
    st.markdown(badge("꼬리질문", "orange") + (f" {q['parent_order_no']}번 문항 답변과 연결된 질문입니다." if q["parent_order_no"] else ""))
else:
    st.markdown(badge("기본 질문", "blue"))
st.markdown(f"### Q. {q['content']}")
if q["related_files"]:
    st.caption("관련 파일: " + ", ".join(f"`{f}`" for f in q["related_files"]))

busy = st.session_state.get("busy", False)
err = st.session_state.get("run_error")
if err is not None and not busy:
    error_box(err)

if p.next_pending:
    # 답변은 저장되었으나 다음 질문을 만들지 못한 상태: 다음 문항 결정만 다시 실행한다.
    st.text_area("제출한 답변", value=p.question_answer or "", height=160, disabled=True, key=f"saved_{q['id']}")
    st.info("답변은 저장되었습니다. 다음 질문을 준비하지 못했습니다.")
    if st.button("다시 시도", type="primary", key="retry_next", disabled=busy):
        st.session_state["busy"] = True
        st.session_state["advance_request"] = True
        st.session_state.pop("run_error", None)
        st.rerun()
else:
    answer = st.text_area("답변", key=f"answer_{q['id']}", height=200, max_chars=MAX_ANSWER_CHARS, disabled=busy,
                          placeholder="코드를 근거로 자신의 말로 설명해 보세요. (최대 3,000자)")
    st.caption(f"{len((answer or '').strip())} / {MAX_ANSWER_CHARS}자")
    if st.button("답변 제출", type="primary", key="submit_answer", disabled=busy):
        st.session_state.pop("run_error", None)
        text = (answer or "").strip()
        if not text:
            st.session_state["run_error"] = AnswerValidationError()
            st.rerun()
        st.session_state["busy"] = True
        token = st.session_state.setdefault(f"token_{q['id']}", uuid.uuid4().hex)  # 문항당 하나: 재제출은 같은 토큰
        st.session_state["answer_request"] = {"question_id": q["id"], "text": text, "token": token}
        st.rerun()

if busy:
    req = st.session_state.get("answer_request")
    with st.status("다음 질문을 준비하는 중" if st.session_state.get("advance_request") else "답변을 저장하는 중",
                   expanded=True) as status:
        try:
            if st.session_state.pop("advance_request", None):
                advance_interview(get_db(), get_ai(), iid)
            elif req:
                submit_answer(get_db(), get_ai(), iid, req["question_id"], req["text"], req["token"], MAX_ANSWER_CHARS)
        except Exception as raw:  # noqa: BLE001 — 예상 밖 오류도 안내하고 처리 중 상태를 해제
            exc = as_app_error(raw)
            status.update(label="처리하지 못했습니다", state="error")
            st.session_state["run_error"] = exc
        else:
            status.update(label="완료", state="complete")
    st.session_state.pop("answer_request", None)
    st.session_state["busy"] = False
    st.rerun()
