@meta 08|v0.1 · 2026.11.30|API 명세서|6단계 · 외부 API 사용 규격과 내부 서비스 인터페이스 // GitHub 기반 AI 기술 면접 시스템  ·  설계 초안 v0.1

# 1. 개요

Streamlit 기반이므로 자체 REST API 서버는 만들지 않는다(CLAUDE.md 6단계). 본 문서는 ① 외부 API(GitHub REST API, 생성형 AI API)의 요청·응답·실패 처리와 ② 화면이 호출하는 내부 서비스 함수의 인터페이스를 정의한다. 외부 API 규격은 2026-11-30에 공식 문서를 확인해 작성했으며 실제 호출 테스트는 수행하지 않았다. 구현 시 공식 문서를 다시 확인한다.

# 2. GitHub REST API

## 2.1 공통 규칙

@widths 25 75
| 항목 | 내용 |
| --- | --- |
| 기본 주소 | `https://api.github.com` |
| 헤더 | `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`(구현 시 지원 버전 재확인), `User-Agent: AreYouSure-interview` |
| 인증 | 공개 저장소는 인증 없이 조회 가능. `GITHUB_TOKEN`이 있으면 `Authorization: Bearer <token>` 추가 |
| 요청 한도 | 공식 문서 기준 인증 없는 요청은 시간당 60회(IP 기준), 인증된 사용자는 시간당 5,000회. 한도 초과 시 403 또는 429 응답 |
| 한도 헤더 | `x-ratelimit-remaining`, `x-ratelimit-reset`(epoch 초), `retry-after`(있을 경우) |
| 라이브러리 | Requests. 연결 10초·읽기 30초 시간 제한, 5xx·연결 오류만 최대 2회 재시도 |

## 2.2 사용 엔드포인트

@widths 26 34 40
| 목적 | 요청 | 사용하는 응답 필드 |
| --- | --- | --- |
| 저장소 조회 | `GET /repos/{owner}/{repo}` | `full_name`, `html_url`, `private`, `default_branch`, `description`, `size` |
| 기본 브랜치 커밋 고정 | `GET /repos/{owner}/{repo}/branches/{branch}` | `commit.sha` (40자) |
| 파일 트리 | `GET /repos/{owner}/{repo}/git/trees/{commit_sha}?recursive=1` | `tree[].path`, `type`(blob/tree/commit), `mode`, `size`, `sha`, `truncated` |
| 파일 내용 | `GET /repos/{owner}/{repo}/git/blobs/{blob_sha}` | `content`(항상 Base64), `encoding`, `size` |
| 한도 확인(선택) | `GET /rate_limit` | `resources.core.remaining`, `reset` |

트리 응답: recursive 사용 시 tree 배열은 최대 100,000개·7MB로 제한되며, 초과하면 `truncated: true`가 반환된다. 이 경우 분석 범위에 "파일 목록 일부만 확인"을 기록하고 받은 목록으로 계속 진행한다(하위 트리 개별 조회는 필수 범위에서 제외).

blob 조회: 트리에서 얻은 blob SHA로 조회하므로 분석 커밋의 내용과 정확히 일치한다. 공식 문서 기준 100MB까지 지원하지만 본 시스템은 파일 크기 필터(100KB)를 먼저 적용하므로 큰 파일은 요청하지 않는다. Base64 디코딩 후 UTF-8 디코딩에 실패하거나 NUL 바이트가 있으면 바이너리로 제외한다.

## 2.3 응답 상태별 처리

@widths 18 42 40
| 상태 | 판단 | 처리 |
| --- | --- | --- |
| 200 | 정상 | 필요한 필드만 DTO로 변환 |
| 301 | 저장소 이름 변경·이전 | Requests 자동 리디렉션을 따르고, 응답 full_name으로 등록 |
| 401 | 토큰 오류·만료 | GitHubAuthError(M-GH-04) — 재시도 안 함 (8단계 실측 중 추가) |
| 403 / 429 + remaining=0 또는 retry-after | 요청 한도 초과 | GitHubRateLimitError(reset 시각) — 재시도 안 함 |
| 403 (그 외) | 접근 거부 | RepoNotFoundError와 동일 안내(접근 불가) |
| 404 | 저장소 없음 또는 비공개 | RepoNotFoundError |
| 409 | 빈 저장소(Git 데이터 없음) | EmptyRepositoryError |
| 5xx, 시간 초과, 연결 오류 | 일시 오류 | 최대 2회 재시도 후 ExternalServiceError |
| `private: true` | 비공개 저장소(토큰으로 접근된 경우) | 초기 범위 밖이므로 RepoNotFoundError와 같이 처리 |

## 2.4 저장소 URL 규칙

허용: `https://github.com/{owner}/{repo}`, 끝의 `/`, `.git`, `http://`, `www.` 표기(정규화). owner는 영문·숫자·하이픈 1~39자, repo는 영문·숫자·`.`·`-`·`_` 1~100자. `/tree/...`, `/blob/...` 등 하위 경로가 붙으면 저장소 주소만 추출하지 않고 형식 오류로 안내한다(사용자 의도 확인 목적, 초기 결정).

# 3. 생성형 AI API

## 3.1 제공자 인터페이스

```
class AIProvider(Protocol):
    name: str                      # "gemini", "mock"
    model: str
    def generate_json(self, system_prompt: str, user_prompt: str,
                      json_schema: dict, timeout_s: int = 60) -> AIRawResponse: ...

@dataclass
class AIRawResponse:
    text: str                      # 모델이 반환한 JSON 문자열
    model: str
    latency_ms: int
    input_tokens: int | None       # 제공자가 반환할 때만
    output_tokens: int | None
```

ai_service는 제공자에 관계없이 ① 프롬프트 렌더링 → ② `generate_json` 호출 → ③ `json.loads` → ④ Pydantic `model_validate` → ⑤ 형식 오류 시 1회 재요청 순서로 처리한다. 제공자 교체는 `AI_PROVIDER` 환경변수와 구현 클래스 추가로 수행한다(NF08).

## 3.2 Gemini API (우선 검토 후보)

@widths 25 75
| 항목 | 내용 (2026-11-30 공식 문서 확인, 실제 호출 미실행) |
| --- | --- |
| 요청 | `POST https://generativelanguage.googleapis.com/v1beta/models/{AI_MODEL}:generateContent` |
| 인증 헤더 | `x-goog-api-key: {GEMINI_API_KEY}` (URL 쿼리에 키를 넣지 않음) |
| 구조화 출력 | 응답을 JSON Schema에 맞추도록 설정 가능. 현재 REST 예시는 `generationConfig.responseFormat.text`에 `mimeType`과 `schema`를 지정하며, Python SDK는 `response_mime_type`·`response_json_schema`를 사용 |
| 지원 스키마 | string, number, integer, boolean, object, array, null 및 properties/required/enum/minimum/maximum/items 등 일부 키워드. 지원하지 않는 키워드는 무시됨 |
| 보장 범위 | 문서상 문법적으로 유효한 JSON과 스키마 준수는 보장하나 의미의 정확성은 보장하지 않으므로 애플리케이션에서 값 검증이 필요 → Pydantic 검증과 근거 대조를 그대로 수행 |
| 모델 | 미확정. 사용 가능한 모델명·가격·호출 한도를 확인한 뒤 `AI_MODEL`에 기록 |
| 호출 방식 | Requests로 REST 직접 호출(신규 의존성 없음)을 기본안으로 하고, 공식 SDK(google-genai) 사용 여부는 8단계에서 결정. 필드명이 바뀔 수 있으므로 요청 본문 생성은 GeminiProvider 안에만 둔다 |

요청 본문 예시(구현 시 공식 문서로 재확인):

```
{
  "systemInstruction": {"parts": [{"text": "<common_system + 기능별 지침>"}]},
  "contents": [{"role": "user", "parts": [{"text": "<입력 데이터 영역 포함 프롬프트>"}]}],
  "generationConfig": {
    "temperature": 0.2,
    "responseFormat": {"text": {"mimeType": "APPLICATION_JSON", "schema": { ...응답 JSON Schema... }}}
  }
}
```

## 3.3 AI 오류 처리

@widths 30 70
| 상황 | 처리 |
| --- | --- |
| API 키 없음 | 호출 전 AIConfigError(M-AI-03) |
| 429, 5xx, 시간 초과 | 지수 백오프 최대 2회 → ExternalServiceError(M-AI-01) |
| 400 (요청 형식·스키마 거부) | 재시도하지 않음, 개발 오류로 로그 기록 후 M-AI-02 |
| 안전 필터 등으로 빈 응답 | AIResponseFormatError → 1회 재요청 |
| JSON 파싱 실패 / Pydantic 검증 실패 | 오류 요약을 덧붙여 1회 재요청 → 실패 시 AIResponseFormatError(M-AI-02) |
| 근거 검증 실패 | 형식 오류가 아님. 해당 근거 제거 후 판단 보류 규칙 적용(재요청하지 않음) |
| 면접당 호출 상한 초과 | 호출 전 AIBudgetExceededError(M-AI-04) |

# 4. 내부 서비스 인터페이스

모든 함수는 성공 시 Pydantic DTO 또는 기본 타입을 반환하고, 실패 시 utils/errors.py의 예외를 발생시킨다(06 문서 8.1). 화면은 예외 코드로 메시지 카탈로그를 조회한다.

## 4.1 github_service

@widths 42 58
| 함수 | 설명 |
| --- | --- |
| `parse_repo_url(url: str) -> RepoRef` | URL 정규화·검증. RepoRef(owner, repo, normalized_url). 실패: InvalidRepoUrlError |
| `get_repository(ref: RepoRef) -> RepoInfo` | full_name, default_branch, private, description, html_url |
| `get_branch_head(ref, branch: str) -> str` | 커밋 SHA 40자 |
| `get_tree(ref, commit_sha: str) -> TreeResult` | entries: list[TreeEntry(path, type, mode, size, sha)], truncated |
| `get_blob_text(ref, blob_sha: str) -> str or None` | UTF-8 텍스트. 바이너리·디코딩 실패 시 None |

## 4.2 project_service

@widths 42 58
| 함수 | 설명 |
| --- | --- |
| `register_and_analyze(url: str, on_step: Callable[[StepEvent], None]) -> AnalysisView` | 06 문서 5.1 흐름 전체. StepEvent(step, status, detail). 실패: InvalidRepoUrlError, DuplicateProjectError(project_id), RepoNotFoundError, GitHubRateLimitError, EmptyRepositoryError, NoAnalyzableFileError, AI 계열 예외 |
| `retry_analysis(analysis_id: int, on_step) -> AnalysisView` | FAILED 분석을 같은 커밋으로 다시 수행 |
| `list_projects() -> list[ProjectSummary]` | S01 목록(최신 분석 상태 포함) |
| `get_analysis_view(project_id: int) -> AnalysisView` | S03 표시 데이터(기술 스택, 기능, 파일 역할, 구조 트리, 제외 목록, 제한) |

## 4.3 interview_service

@widths 42 58
| 함수 | 설명 |
| --- | --- |
| `start_interview(project_id: int, settings: InterviewSettings) -> int` | 면접 생성·질문 계획·1번 문항 확정 후 interview_id 반환. InterviewSettings(type, difficulty, total_questions ∈ {3,5,10,15}, follow_up_enabled) |
| `get_progress(interview_id: int) -> InterviewProgress` | 현재 문항(QuestionView), current_no, total, status, 현재 문항 답변 여부 |
| `issue_submit_token(interview_id: int) -> str` | form 렌더링용 1회성 토큰 |
| `submit_answer(interview_id, question_id, text, submit_token) -> InterviewProgress` | 멱등 제출과 다음 문항 결정(06 문서 5.3). 마지막 문항 답변이 저장되면 `all_answered=True`를 반환하고 화면이 evaluate_interview를 호출 |
| `retry_next_question(interview_id: int) -> InterviewProgress` | 다음 질문 생성 실패 시 재시도 |
| `list_interviews(project_id: int or None) -> list[InterviewSummary]` | S01 최근 기록, S07 목록 |

## 4.4 question_service

@widths 42 58
| 함수 | 설명 |
| --- | --- |
| `plan_base_questions(analysis, settings) -> list[QuestionDraft]` | question_generation 프롬프트, N개 후보, 중복·근거 검사 |
| `decide_follow_up(interview, question, answer) -> QuestionDraft or None` | follow_up_question 프롬프트. need_follow_up=false 또는 중복이면 None |
| `is_duplicate(candidate: str, existing: list[str]) -> bool` | 정규화 문자열 비교 + 문자 3-gram 자카드 유사도 ≥ 0.6(초기값) 또는 같은 대상 청크·같은 의도 |

## 4.5 evaluation_service

@widths 42 58
| 함수 | 설명 |
| --- | --- |
| `evaluate_interview(interview_id, on_progress) -> InterviewResult` | 문항별 평가, 점수 계산, 최종 평가, 상태 갱신 |
| `retry_failed_evaluations(interview_id, on_progress) -> InterviewResult` | FAILED 문항만 재평가 후 재계산 |
| `compute_scores(evaluations: list[EvaluationScores]) -> ScoreSummary` | 순수 함수. 06 문서 6절 규칙(AI 미사용) |
| `get_result(interview_id: int) -> InterviewResult` | S06 조회 모드용(외부 호출 없음) |

## 4.6 ai_service · code_retriever · validator

@widths 42 58
| 함수 | 설명 |
| --- | --- |
| `ai_service.run(prompt_name, version, variables: dict, schema: type[BaseModel], budget: CallBudget or None) -> BaseModel` | 렌더링·호출·검증·형식 재요청. budget 초과 시 AIBudgetExceededError |
| `code_retriever.build_index(analysis_id) -> RetrieverIndex` | 파일 경로 토큰, 심볼, 기술 키워드 색인 |
| `code_retriever.search(index, query: str, hints: SearchHints, k=5) -> list[Chunk]` | 키워드 점수(심볼 일치 > 경로 일치 > 본문 일치) 상위 k개 |
| `validator.verify_evidence(items: list[Evidence], snapshot: AnalysisSnapshot) -> list[EvidenceCheck]` | 경로 존재(INCLUDED), 1 ≤ start ≤ end ≤ line_count, 범위가 제공 청크 안에 있는지, 발췌 코드가 해당 라인에 공백 정규화 후 포함되는지 |

# 5. 주요 DTO (schemas/)

@widths 25 75
| DTO | 필드 |
| --- | --- |
| Evidence | file_path, start_line, end_line, code_excerpt(≤ 20줄), explanation |
| EvidenceCheck | evidence, valid(bool), reason(NOT_FOUND / OUT_OF_RANGE / NOT_IN_PROVIDED_CHUNK / EXCERPT_MISMATCH / OK) |
| AnalysisView | project, commit_sha, summary, tech_stack[], features[], file_roles[], tree_text, excluded_files[], limitations[] |
| QuestionView | question_id, order_no, kind, parent_order_no, content, related_files[] |
| InterviewProgress | interview_id, status, current_no, total, question(QuestionView or None), all_answered(bool) |
| InterviewResult | 헤더 정보, total_score or None, criteria[](name, max, rate or None, excluded), verdict_counts, items[](질문, 답변, 판정, 점수, 이유, 근거, 부족한 설명, 모범 답변), weak_topics[] |

AI 응답 스키마(ProjectAnalysisResult, QuestionPlanResult, FollowUpResult, AnswerEvaluationResult, FinalEvaluationResult)는 09 AI 프롬프트 설계서에서 정의한다.

# 6. 미확정 사항

- AI 제공자·모델·키·비용·호출 한도: 사용자 확인 필요. 확인 전에는 MockProvider로 흐름을 개발·테스트할 수 있다.
- Gemini REST 필드명(`responseFormat` 등)은 최근 문서 기준이며 구현 직전에 다시 확인한다.
- GitHub API 버전 헤더 값은 구현 시 공식 문서의 지원 버전을 확인한다.
- 모든 외부 API 호출은 아직 실행하지 않았다.
