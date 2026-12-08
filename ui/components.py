"""공통 화면 요소 (05 UI/UX 설계서 4절): 상태 배지, 근거 카드, 오류 박스, 시간 표시."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from utils.errors import AppError

KST = ZoneInfo("Asia/Seoul")

LANG_FOR_CODE = {"java": "java", "python": "python", "javascript": "javascript", "typescript": "typescript",
                 "config": "yaml", "markdown": "markdown", "css": "css", "html": "html", "sql": "sql", "kotlin": "kotlin"}

ANALYSIS_STATUS = {"RUNNING": ("분석 중", "blue"), "COMPLETED": ("분석 완료", "green"), "FAILED": ("분석 실패", "red")}
ITEM_STATUS = {"확인": "green", "판단 보류": "gray"}
EXCLUDE_REASON = {
    "SENSITIVE_PATH": "민감정보 의심 경로", "SENSITIVE_CONTENT": "민감정보 의심 내용", "TOO_LARGE": "크기 초과",
    "BINARY": "바이너리", "BUILD_OR_DEPENDENCY": "빌드·의존성", "UNSUPPORTED": "미지원 형식",
    "LIMIT_EXCEEDED": "수량 상한", "DECODE_ERROR": "텍스트 아님",
}
EVIDENCE_REASON = {
    "NOT_IN_PROVIDED_CHUNK": "제공하지 않은 코드 위치", "PATH_MISMATCH": "경로 불일치", "NOT_FOUND": "파일 없음",
    "OUT_OF_RANGE": "라인 범위 오류", "EXCERPT_MISMATCH": "코드 발췌 불일치",
    "RANGE_TOO_LONG": "근거 범위가 너무 넓음", "EXCERPT_TOO_LONG": "코드 발췌가 너무 김", "EMPTY_EXCERPT": "코드 발췌 없음",
}


def to_kst(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M")


def badge(text: str, color: str) -> str:
    """색과 글자를 함께 쓰는 배지(색에만 의존하지 않음)."""
    return f":{color}-background[{text}]"


def analysis_badge(status: str) -> str:
    label, color = ANALYSIS_STATUS.get(status, (status, "gray"))
    return badge(label, color)


def item_badge(status: str) -> str:
    return badge(status, ITEM_STATUS.get(status, "gray"))


def error_box(exc: AppError, retry_key: str | None = None) -> bool:
    """오류 원인 + 다음 행동. 기술 상세는 접어 둔다. 다시 시도 버튼을 눌렀으면 True."""
    st.error(exc.user_message)
    if exc.detail:
        with st.expander("기술 상세"):
            st.caption(f"오류 코드 {exc.code}")
            st.text(exc.detail)
    if retry_key:
        return st.button("다시 시도", key=retry_key)
    return False


def evidence_card(ev: dict, commit_sha: str, language: str = "", code_lines: list[str] | None = None) -> None:
    """근거 카드: 분석 커밋, 파일 경로, 라인 범위, 코드, 판단 이유 (05 문서 4.1절)."""
    with st.container(border=True):
        st.caption(f"커밋 {commit_sha[:7]} · `{ev['file_path']}` · L{ev['start_line']}–L{ev['end_line']}")
        if code_lines is not None:
            st.code("\n".join(code_lines), language=LANG_FOR_CODE.get(language, None), line_numbers=True)
        else:
            st.code(ev.get("code_excerpt", ""), language=LANG_FOR_CODE.get(language, None))
        if ev.get("explanation"):
            st.markdown(f"판단 이유: {ev['explanation']}")


VERDICT = {"MATCH": ("일치", "green"), "PARTIAL": ("부분 일치", "orange"), "MISMATCH": ("불일치", "red"),
           "UNDETERMINED": ("판단 보류", "gray")}


def verdict_badge(verdict: str | None) -> str:
    label, color = VERDICT.get(verdict or "", ("평가 실패", "red"))
    return badge(label, color)


def evaluation_card(q, commit_sha: str, lang_by_path: dict, get_lines) -> None:
    """문항별 평가 결과: 판정, 근거(분석 커밋의 실제 코드), 부족·잘못된 설명, 개선 답변 (05 문서 5.6절).

    q: 답변·평가를 함께 적재한 Question. get_lines(path, start, end) → 실제 코드 줄 목록 또는 None.
    """
    ev = q.answer.evaluation if q.answer else None
    kind = "꼬리질문" if q.kind == "FOLLOW_UP" else "기본 질문"
    st.markdown(f"**문항 {q.order_no}** · {kind} · {verdict_badge(ev.verdict if ev and ev.status == 'DONE' else None)}"
                + (f" · {ev.question_score}점" if ev and ev.question_score is not None else ""))
    st.markdown(f"Q. {q.content}")
    with st.expander("내 답변"):
        st.write(q.answer.content if q.answer else "-")
    if ev is None or ev.status != "DONE":
        st.warning("이 문항은 평가하지 못했습니다. 평가를 다시 시도해 주세요.")
        return
    if ev.verdict == "UNDETERMINED":
        st.info("판단 보류 — 제공된 코드로 확인할 수 없음")
    st.write(ev.reasoning or "")
    for ev_item in ev.evidence_json or []:
        evidence_card(ev_item, commit_sha, lang_by_path.get(ev_item["file_path"], ""),
                      get_lines(ev_item["file_path"], ev_item["start_line"], ev_item["end_line"]))
    if ev.invalid_evidence_count:
        st.caption(f"AI가 제시한 근거 {ev.invalid_evidence_count}개는 분석 커밋의 실제 코드에서 확인되지 않아 표시하지 않았습니다.")
    if ev.original_verdict:
        st.caption(f"근거가 확인되지 않아 AI 판정({VERDICT[ev.original_verdict][0]})을 판단 보류로 조정했습니다.")
    if ev.missing_points_json:
        st.markdown("**부족한 설명**\n" + "\n".join(f"- {p}" for p in ev.missing_points_json))
    if ev.incorrect_points_json:
        st.markdown("**잘못된 설명**\n" + "\n".join(f"- {p}" for p in ev.incorrect_points_json))
    if ev.model_answer:
        with st.expander("개선 답변 (코드에 근거한 예시)"):
            st.write(ev.model_answer)


INTERVIEW_STATUS = {"IN_PROGRESS": "미완료", "EVALUATING": "평가 중", "COMPLETED": "완료", "EVALUATION_FAILED": "평가 실패"}


def interview_score_text(iv: dict) -> str:
    """상태가 완료가 아니거나 평가 가능 항목이 없으면 '-' (05 문서 5.7절)."""
    return str(iv["total_score"]) if iv["status"] == "COMPLETED" and iv["total_score"] is not None else "-"
