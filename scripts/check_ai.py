"""Gemini API 연결 확인 (8단계 4번 실측).

실행: python scripts/check_ai.py
1) 사용 가능한 Gemini 모델 목록에서 .env의 AI_MODEL이 있는지 확인 (요청 1회)
2) answer_evaluation 프롬프트를 작은 예제 코드로 1회 실행해 구조화 응답·Pydantic 검증을 확인 (요청 1~2회)
- API 키는 출력하지 않는다. 무료 등급 요청 한도를 고려해 최대 3회만 호출한다.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import requests  # noqa: E402

from config import load_settings  # noqa: E402
from schemas.evaluation_schema import AnswerEvaluationResult  # noqa: E402
from services.ai_service import AIService, CallBudget, create_provider  # noqa: E402
from utils.errors import AppError  # noqa: E402

SAMPLE_CHUNK = """[chunk_id: 1:1-12] path: src/main/java/demo/UserService.java (lines 1-12)
   1 | package demo;
   2 |
   3 | public class UserService {
   4 |     private final UserRepository userRepository;
   5 |     private final PasswordEncoder passwordEncoder;
   6 |
   7 |     public User login(String email, String rawPassword) {
   8 |         User user = userRepository.findByEmail(email)
   9 |             .orElseThrow(() -> new UserNotFoundException(email));
  10 |         if (!passwordEncoder.matches(rawPassword, user.getPasswordHash())) throw new InvalidPasswordException();
  11 |         return user;
  12 |     }"""

VARIABLES = {
    "difficulty_label": "보통",
    "question_kind": "기본 질문",
    "parent_context": "없음",
    "question": "UserService.login()에서 로그인 실패는 어떻게 처리되나요?",
    "question_intent": "로그인 실패 경로별 예외 처리 이해",
    "expected_points": ["사용자가 없으면 UserNotFoundException", "비밀번호 불일치 시 InvalidPasswordException"],
    "answer": "이메일로 사용자를 찾고 없으면 예외를 던집니다. 비밀번호는 잘 모르겠습니다.",
    "code_chunks": SAMPLE_CHUNK,
}


def list_models(api_key: str) -> list[str]:
    resp = requests.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        headers={"x-goog-api-key": api_key}, params={"pageSize": 1000}, timeout=30,
    )
    if resp.status_code != 200:
        print(f"  모델 목록 조회 실패: HTTP {resp.status_code}")
        return []
    names = []
    for m in resp.json().get("models", []):
        if "generateContent" in (m.get("supportedGenerationMethods") or []):
            names.append(m.get("name", "").removeprefix("models/"))
    return names


def main() -> int:
    s = load_settings()
    print(f"AI_PROVIDER={s.ai_provider} / AI_MODEL={s.ai_model or '(비어 있음)'} / 키={'설정됨' if s.gemini_api_key else '없음'}")
    if s.ai_provider != "gemini":
        print("AI_PROVIDER가 gemini가 아니므로 실제 호출을 하지 않습니다.")
        return 1

    print("\n[1] 사용 가능한 모델 확인")
    names = list_models(s.gemini_api_key)
    flash = [n for n in names if "flash" in n]
    print(f"  generateContent 지원 모델 {len(names)}개, 그중 flash: {', '.join(flash[:12]) or '없음'}")
    print(f"  AI_MODEL '{s.ai_model}' 사용 가능: {'예' if s.ai_model in names else '아니오(목록에 없음)'}")

    print("\n[2] 구조화 응답 실측 (answer_evaluation, 예제 코드)")
    try:
        provider = create_provider(s)
        svc = AIService(provider, prompt_version=s.prompt_version, timeout_s=s.limits.ai_timeout_s)
        result = svc.run("answer_evaluation", VARIABLES, AnswerEvaluationResult, budget=CallBudget(limit=2))
    except AppError as exc:
        print(f"  [오류 {exc.code}] {exc.user_message}\n  상세: {exc.detail}")
        return 1
    d, m = result.data, result.meta
    print(f"  모델: {m.model} / 시도 {m.attempts}회 / {m.latency_ms} ms / 토큰 입력 {m.input_tokens}, 출력 {m.output_tokens}")
    print(f"  구조화 출력 방식: {getattr(provider, 'schema_mode', '-')} / 사고 수준: {getattr(provider, 'thinking_level', '') or '모델 기본값'}")
    if m.errors:
        print("  1차 형식 오류:", m.errors[0][:200])
    print(f"  판정: {d.verdict} / 점수: {d.scores.model_dump()}")
    print(f"  판정 이유: {d.reasoning[:200]}")
    for ev in d.evidence:
        print(f"  근거: {ev.file_path} L{ev.start_line}-{ev.end_line} ({ev.chunk_id})")
    print(f"  부족한 설명: {d.missing_points}")
    print("\nPydantic 검증 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
