"""8단계 10번: 답변 제출·꼬리질문·중복 방지 (MockProvider, 실제 API 없음)."""
import json

import pytest

pytest.importorskip("sqlalchemy")

from database import repository as repo  # noqa: E402
from database.connection import Database  # noqa: E402
from services import code_analyzer as ca  # noqa: E402
from services.ai_service import AIService  # noqa: E402
from services.interview_service import advance_interview, call_limit, get_progress, start_interview, submit_answer  # noqa: E402
from services.project_service import _collection_from_db  # noqa: E402
from services.providers.mock_provider import MockProvider  # noqa: E402
from services.question_service import InterviewSettings, select_question_chunks  # noqa: E402
from tests.test_interview_service import plan_json  # noqa: E402
from tests.test_ui_pages import seed  # noqa: E402
from utils.errors import AIUnavailableError, AnswerTooLongError, AnswerValidationError, StorageError  # noqa: E402

ANSWER = "login 메서드는 사용자를 찾지 못하면 예외를 던지고 컨트롤러에서 처리합니다."
FOLLOW_Q = "방금 사용자를 찾지 못하면 예외를 던진다고 하셨는데, 그 예외는 어디에서 처리되나요?"
FOLLOW_Q2 = "그렇다면 예외 처리 이후에 응답 코드는 어떻게 결정되나요? 컨트롤러 코드를 기준으로 설명해 주세요."
FOLLOW_Q3 = "컨트롤러가 예외를 받은 뒤 로그는 어떻게 남기도록 구성되어 있나요? 설정 코드를 기준으로 설명해 주세요."


class FlakyProvider(MockProvider):
    """fail=True인 동안 follow_up_question 호출이 네트워크 오류로 실패한다."""
    fail = False

    def generate_json(self, system_prompt, user_prompt, json_schema, timeout_s=60):
        if self.fail and "[prompt:follow_up_question]" in user_prompt:
            self.calls.append({"name": "follow_up_question"})
            raise AIUnavailableError("429")
        return super().generate_json(system_prompt, user_prompt, json_schema, timeout_s)


def follow_json(db, pid, content=FOLLOW_Q, need=True, reason="답변이 예외 처리 위치를 다루지 않았다.", cid=None,
                intent="예외 처리 위치 확인"):
    if not need:
        return json.dumps({"need_follow_up": False, "reason": reason, "question": None}, ensure_ascii=False)
    if cid is None:
        aid = repo.latest_analysis_id(db, pid)
        d = ca.build_docs(_collection_from_db(repo.load_collection_parts(db, aid)).files)
        cid = select_question_chunks(d, "COMPREHENSIVE", set())[0].chunk_id
    q = {"content": content, "intent": intent, "expected_points": ["예외 처리기"],
         "target_chunk_ids": [cid], "related_files": ["src/UserService.java"]}
    return json.dumps({"need_follow_up": True, "reason": reason, "question": q}, ensure_ascii=False)


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "ans.db"
    pid = seed(path)
    db = Database(path)
    yield db, pid
    db.dispose()


def make(db, pid, n=3, follow_up=True, follows=(), provider_cls=MockProvider):
    provider = provider_cls({"question_generation": [plan_json(db, pid, n)], "follow_up_question": list(follows)})
    ai = AIService(provider)
    iid = start_interview(db, ai, pid, InterviewSettings("COMPREHENSIVE", "NORMAL", n, follow_up))
    return ai, provider, iid


def answer(db, ai, iid, token, text=ANSWER):
    p = get_progress(db, iid)
    return submit_answer(db, ai, iid, p.question["id"], text, token)


def follow_calls(provider):
    return sum(1 for c in provider.calls if c["name"] == "follow_up_question")


def states(db, iid):
    return [(q.kind, q.status, q.order_no) for q in repo.get_interview_detail(db, iid).questions]


# ---------- 입력 검증 ----------
@pytest.mark.parametrize("text", ["", "   ", "\n\t "])
def test_empty_answer_rejected(env, text):
    db, pid = env
    ai, provider, iid = make(db, pid)
    with pytest.raises(AnswerValidationError):
        answer(db, ai, iid, "t1", text)
    assert repo.get_interview_detail(db, iid).questions[0].answer is None
    assert follow_calls(provider) == 0


def test_too_long_answer_rejected(env):
    db, pid = env
    ai, provider, iid = make(db, pid)
    with pytest.raises(AnswerTooLongError):
        answer(db, ai, iid, "t1", "가" * 3001)
    assert repo.get_interview_detail(db, iid).questions[0].answer is None
    answer(db, ai, iid, "t2", "가" * 3000)  # 경계값은 허용
    assert repo.get_interview_detail(db, iid).questions[0].answer.char_count == 3000


def test_answer_is_stripped(env):
    db, pid = env
    ai, _, iid = make(db, pid, follow_up=False)
    answer(db, ai, iid, "t1", "  앞뒤 공백  ")
    assert repo.get_interview_detail(db, iid).questions[0].answer.content == "앞뒤 공백"


def test_unasked_question_rejected(env):
    db, pid = env
    ai, _, iid = make(db, pid)
    planned = repo.get_interview_detail(db, iid).questions[1]  # PLANNED 상태
    with pytest.raises(StorageError):
        submit_answer(db, ai, iid, planned.id, ANSWER, "t1")


# ---------- 중복 제출 ----------
def test_double_submit_saves_one_answer(env):
    db, pid = env
    ai, provider, iid = make(db, pid, follows=[follow_json(db, pid, need=False)])
    p = get_progress(db, iid)
    qid = p.question["id"]
    p1 = submit_answer(db, ai, iid, qid, ANSWER, "same-token")
    p2 = submit_answer(db, ai, iid, qid, "다른 내용으로 다시 제출", "same-token")  # 같은 문항 재제출
    p3 = submit_answer(db, ai, iid, qid, "또 다른 내용", "other-token")
    iv = repo.get_interview_detail(db, iid)
    answers = [q.answer for q in iv.questions if q.answer]
    assert len(answers) == 1 and answers[0].content == ANSWER
    assert p1.current_no == p2.current_no == p3.current_no == 2  # 다음 문항은 한 번만 진행
    assert follow_calls(provider) == 1  # 재제출은 AI를 다시 부르지 않음


# ---------- 꼬리질문 ----------
def test_follow_up_inserted_drops_last_base_and_keeps_total(env):
    db, pid = env
    ai, provider, iid = make(db, pid, 3, follows=[follow_json(db, pid), follow_json(db, pid, need=False)])
    p = answer(db, ai, iid, "t1")
    assert p.question["kind"] == "FOLLOW_UP" and p.question["order_no"] == 2 and p.question["parent_order_no"] == 1
    assert p.question["content"] == FOLLOW_Q
    # 질문은 id 순: 기본 1(출제), 기본 2(계획 유지), 기본 3(뒤쪽 후보 DROPPED), 꼬리질문(2번 출제)
    assert states(db, iid) == [("BASE", "ASKED", 1), ("BASE", "PLANNED", None), ("BASE", "DROPPED", None),
                               ("FOLLOW_UP", "ASKED", 2)]
    assert (p.current_no, p.total, p.percent) == (2, 3, pytest.approx(1 / 3))
    p = answer(db, ai, iid, "t2", "예외는 컨트롤러 어드바이스에서 처리합니다.")  # 꼬리질문 불필요 → 남은 기본 질문
    assert p.question["kind"] == "BASE" and p.current_no == 3
    p = answer(db, ai, iid, "t3")
    assert p.all_answered and p.percent == 1.0
    iv = repo.get_interview_detail(db, iid)
    assert sum(q.status == "ASKED" for q in iv.questions) == 3 and sum(q.status == "DROPPED" for q in iv.questions) == 1


def test_follow_up_reason_stored_not_shown(env):
    db, pid = env
    ai, _, iid = make(db, pid, follows=[follow_json(db, pid, reason="내부 판단 사유 XYZ")])
    p = answer(db, ai, iid, "t1")
    fq = [q for q in repo.get_interview_detail(db, iid).questions if q.kind == "FOLLOW_UP"][0]
    assert fq.follow_up_reason == "내부 판단 사유 XYZ" and fq.intent
    assert "XYZ" not in json.dumps(p.question, ensure_ascii=False)  # 화면용 데이터에 사유 없음


def test_no_follow_up_stores_reason_on_parent(env):
    db, pid = env
    ai, _, iid = make(db, pid, follows=[follow_json(db, pid, need=False, reason="충분히 확인함")])
    answer(db, ai, iid, "t1")
    iv = repo.get_interview_detail(db, iid)
    assert iv.questions[0].follow_up_reason == "충분히 확인함"
    assert [q.status for q in iv.questions] == ["ASKED", "ASKED", "PLANNED"]


def test_consecutive_follow_ups_limited_to_two(env):
    db, pid = env
    follows = [follow_json(db, pid, FOLLOW_Q), follow_json(db, pid, FOLLOW_Q2, intent="HTTP 응답 코드 결정 방식"), follow_json(db, pid, FOLLOW_Q3, intent="로깅 설정 이해")]
    ai, provider, iid = make(db, pid, 5, follows=follows)
    p = answer(db, ai, iid, "t1")
    assert p.question["kind"] == "FOLLOW_UP"
    p = answer(db, ai, iid, "t2", "예외는 컨트롤러 어드바이스의 핸들러 메서드에서 처리합니다.")
    assert p.question["kind"] == "FOLLOW_UP" and p.question["order_no"] == 3
    p = answer(db, ai, iid, "t3", "응답 코드는 핸들러에서 ResponseEntity로 결정하는 예외 처리 구조입니다.")
    assert p.question["kind"] == "BASE" and p.current_no == 4  # 세 번째 연속 꼬리질문은 만들지 않음
    assert follow_calls(provider) == 2


def test_follow_up_disabled_makes_no_ai_call(env):
    db, pid = env
    ai, provider, iid = make(db, pid, 3, follow_up=False)
    p = answer(db, ai, iid, "t1")
    assert p.question["kind"] == "BASE" and follow_calls(provider) == 0


def test_duplicate_follow_up_rejected_then_base_continues(env):
    db, pid = env
    from tests.test_interview_service import CONTENTS
    dup = follow_json(db, pid, content=CONTENTS[1])  # 이미 계획된 기본 질문과 같은 질문
    ai, provider, iid = make(db, pid, 3, follows=[dup])
    p = answer(db, ai, iid, "t1")
    assert p.question["kind"] == "BASE" and p.question["content"] == CONTENTS[1]
    assert not any(q.kind == "FOLLOW_UP" for q in repo.get_interview_detail(db, iid).questions)


def test_unrelated_follow_up_rejected(env):
    db, pid = env
    off = follow_json(db, pid, content="Docker 컨테이너 배포 파이프라인은 어떤 단계로 구성되어 있나요?",
                      reason="배포 주제로 넘어간다.")
    ai, _, iid = make(db, pid, 3, follows=[off])
    p = answer(db, ai, iid, "t1")
    assert p.question["kind"] == "BASE"


def test_follow_up_without_valid_chunk_rejected(env):
    db, pid = env
    bad = follow_json(db, pid, cid="999:1-2")
    ai, _, iid = make(db, pid, 3, follows=[bad])
    assert answer(db, ai, iid, "t1").question["kind"] == "BASE"


def test_format_error_skips_follow_up(env):
    db, pid = env
    ai, provider, iid = make(db, pid, 3, follows=["not json", "not json"])
    p = answer(db, ai, iid, "t1")
    assert p.question["kind"] == "BASE" and p.current_no == 2  # 면접 흐름 유지
    assert repo.get_interview_detail(db, iid).ai_call_count == 1 + 2  # 계획 1 + 형식 오류 재요청 포함 2


# ---------- AI 실패와 다시 시도 ----------
def test_ai_failure_keeps_answer_and_retry_advances(env):
    db, pid = env
    ai, provider, iid = make(db, pid, 3, follows=[follow_json(db, pid)], provider_cls=FlakyProvider)
    provider.fail = True
    with pytest.raises(AIUnavailableError):
        answer(db, ai, iid, "t1")
    p = get_progress(db, iid)
    assert p.answered and p.next_pending and p.current_no == 1 and p.question_answer == ANSWER
    assert len([q for q in repo.get_interview_detail(db, iid).questions if q.answer]) == 1
    provider.fail = False
    p = advance_interview(db, ai, iid)  # 다음 문항 결정만 다시 실행
    assert p.current_no == 2 and p.question["kind"] == "FOLLOW_UP" and not p.next_pending
    assert len([q for q in repo.get_interview_detail(db, iid).questions if q.answer]) == 1  # 답변 중복 저장 없음


def test_advance_is_idempotent(env):
    db, pid = env
    ai, provider, iid = make(db, pid, 3, follows=[follow_json(db, pid, need=False)])
    answer(db, ai, iid, "t1")
    before = states(db, iid)
    advance_interview(db, ai, iid)  # 이미 다음 문항이 확정되어 있으면 변화 없음
    assert states(db, iid) == before and follow_calls(provider) == 1


# ---------- 마지막 문항·호출 상한 ----------
def test_last_question_ends_without_ai_call(env):
    db, pid = env
    ai, provider, iid = make(db, pid, 3, follow_up=False)
    for i in range(3):
        p = answer(db, ai, iid, f"t{i}")
    assert p.all_answered and not p.next_pending and p.status == "IN_PROGRESS" and p.percent == 1.0
    iv = repo.get_interview_detail(db, iid)
    assert iv.ai_call_count == 1 and follow_calls(provider) == 0
    # 종료된 뒤 다시 제출해도 아무 변화 없음
    p2 = submit_answer(db, ai, iid, p.question["id"], "다시", "late")
    assert p2.all_answered and len([q for q in repo.get_interview_detail(db, iid).questions if q.answer]) == 3


def test_ai_call_budget_respected(env):
    db, pid = env
    n = 5
    follows = [follow_json(db, pid, need=False) for _ in range(10)]
    ai, provider, iid = make(db, pid, n, follows=follows)
    for i in range(n):
        answer(db, ai, iid, f"t{i}")
    iv = repo.get_interview_detail(db, iid)
    assert iv.ai_call_count == 1 + (n - 1) and iv.ai_call_count <= call_limit(n)


def test_follow_up_leaves_budget_for_evaluation(env):
    db, pid = env
    n = 3
    ai, provider, iid = make(db, pid, n, follows=[follow_json(db, pid)])
    from sqlalchemy import update
    from database.models import Interview
    with db.session() as s:  # 평가 호출분(N+1)만 남기고 소진된 상황
        s.execute(update(Interview).where(Interview.id == iid).values(ai_call_count=call_limit(n) - (n + 1)))
    p = answer(db, ai, iid, "t1")
    assert follow_calls(provider) == 0 and p.question["kind"] == "BASE"
