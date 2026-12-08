# AreYouSure? — GitHub 기반 AI 기술 면접 시스템

공개 GitHub 저장소를 분석해 **실제 코드에 근거한 기술 면접**을 진행하고, 답변을 코드와 대조해 판정·점수·근거·개선 답변을 보여 주는 학습용 웹 애플리케이션입니다.

> 학습용 피드백입니다. 코드 작성자, 실제 기여도, 채용 가능성을 판정하지 않습니다.

> 이 문서는 8단계 14번 시점의 초안입니다. 실제 Gemini로 전체 흐름을 확인한 뒤 11단계에서 최종본으로 정리합니다.

## 주요 기능

1. **프로젝트 분석** — 공개 저장소 URL 검증, 기본 브랜치·커밋 고정, 주요 파일 수집(민감정보 의심 파일 제외), 기술 스택·주요 기능 분석, 근거 파일·라인 표시
2. **맞춤형 면접** — 유형(구조·기술 스택·소스코드·문제 해결·종합), 난이도, 질문 수(3/5/10/15), 꼬리질문 사용 여부 설정
3. **꼬리질문** — 이전 답변을 이어받는 후속 질문, 중복 방지, 전체 질문 수에 포함
4. **답변 검증** — 판정(일치·부분 일치·불일치·판단 보류), 분석 커밋의 실제 코드 근거, 부족한 설명, 개선 답변
5. **결과와 기록** — 종합·항목별 점수 그래프, 취약 기술, 면접 기록 저장·조회

## 준비물

- Windows, Python 3.14 (개발·검증 환경), Git
- Google AI Studio에서 발급한 Gemini API 키 — 키가 없으면 아래 [API 키 없이 실행하기 (데모 모드)](#api-키-없이-실행하기-데모-모드)로 화면 흐름을 확인할 수 있습니다
- 선택: GitHub 토큰 (없어도 되지만 시간당 60회 제한이 있어 수집 파일이 50개로 줄어듭니다)

## 설치

```powershell
git clone <저장소 주소>
cd AreYouSure
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

실제로 검증한 정확한 버전은 `requirements.lock.txt`에 있습니다. 같은 버전으로 맞추려면 `pip install -r requirements.lock.txt`를 사용하세요.

## 환경 설정 (`.env`)

1. `.env.example`을 복사해 같은 폴더에 `.env`로 저장합니다.

   ```powershell
   copy .env.example .env
   ```

2. 메모장 등으로 `.env`를 열어 값을 채웁니다. **키 값은 이 파일에만 적고 채팅·문서·코드·Git에 올리지 마세요.** `.env`는 `.gitignore`에 등록되어 있습니다.

   | 변수 | 설명 | 예시 |
   | --- | --- | --- |
   | `AI_PROVIDER` | `gemini`(기본) 또는 `mock`(API 키 없이 실행하는 데모 모드) | `gemini` |
   | `GEMINI_API_KEY` | Google AI Studio에서 발급한 키 | (본인 키) |
   | `AI_MODEL` | 사용할 모델명 (영문 소문자·숫자·점·하이픈) | `gemini-3.1-flash-lite` |
   | `AI_THINKING_LEVEL` | 선택. `minimal`/`low`/`medium`/`high`/`default` | `low` |
   | `GITHUB_TOKEN` | 선택. 공개 저장소 조회용 토큰 | (본인 토큰) |
   | `DATABASE_PATH` | 선택. 기본 `data/app.db` | `data/app.db` |

3. 설정이 올바른지 확인합니다. 값은 출력하지 않고 설정 여부만 알려 줍니다.

   ```powershell
   python scripts\check_env.py
   ```

## 실행

```powershell
streamlit run app.py
```

브라우저에서 `http://localhost:8501`이 열립니다.

## API 키 없이 실행하기 (데모 모드)

Gemini API 키가 없어도 등록 → 분석 → 면접 → 꼬리질문 → 평가 → 결과 → 기록까지 화면 흐름 전체를 확인할 수 있습니다. 데모 모드는 외부 AI를 호출하지 않고, 수집한 저장소의 코드 조각을 읽어 정해진 규칙대로 응답을 만듭니다(`services/providers/demo_provider.py`).

1. `.env.example`을 복사해 `.env`를 만듭니다(이미 있으면 건너뜁니다).

   ```powershell
   copy .env.example .env
   ```

2. `.env`에서 아래 값만 바꿉니다. `GEMINI_API_KEY`와 `AI_MODEL`은 비워 두어도 됩니다.

   ```text
   AI_PROVIDER=mock
   DATABASE_PATH=data/demo.db
   ```

   `DATABASE_PATH`를 따로 지정하면 데모 기록이 실제 Gemini로 진행한 기록(`data/app.db`)과 섞이지 않습니다.

3. 실행합니다. 이미 실행 중이었다면 명령 창에서 Ctrl+C로 끄고 다시 실행해야 `.env` 변경이 반영됩니다.

   ```powershell
   streamlit run app.py
   ```

4. **프로젝트 등록**에서 공개 저장소 주소(예: `https://github.com/bestash1278/That-s-Mine`)를 입력하고, 아래 [사용 순서](#사용-순서)대로 진행합니다.

알아 둘 점:

- **인터넷 연결은 필요합니다.** 저장소 수집은 실제 GitHub API를 사용합니다. 토큰이 없으면 시간당 60회 제한이 있어 수집 파일이 50개로 줄어듭니다.
- **AI 결과는 예시입니다.** 분석 요약·질문·꼬리질문·판정·점수·총평은 실제 AI가 만든 것이 아닙니다. 데모 모드에서는 모든 화면 상단과 사이드바에 "데모 모드" 안내가 항상 표시되고, 분석 요약·판정 이유·총평에도 "데모 모드(모의 응답)" 문구가 들어갑니다.
  - 질문: 코드 조각의 파일·클래스·함수 이름으로 유형별 문장 틀을 채웁니다.
  - 꼬리질문: 답변이 200자 미만이고 남은 문항이 있으면 답변의 단어를 이어받아 만듭니다.
  - 판정: 답변 길이와 코드 식별자(클래스·함수·변수 이름) 언급 수로 정합니다. 120자 이상이고 식별자를 2개 이상 언급하면 일치, 40자 이상이고 1개 이상이면 부분 일치, 그 밖에는 불일치입니다.
- **근거 코드는 실제 코드입니다.** 근거는 분석 커밋의 실제 코드 줄을 인용하며, 실제 모드와 같은 근거 검증을 거칩니다.
- **실제 AI로 돌아가기:** `.env`를 `AI_PROVIDER=gemini`로 바꾸고 `GEMINI_API_KEY`, `AI_MODEL`을 채운 뒤, `DATABASE_PATH`를 `data/app.db`로 되돌리고 다시 실행합니다.

### 사용 순서

1. **프로젝트 등록** — 공개 GitHub 저장소 주소를 입력하면 분석이 시작됩니다. 분석이 끝나면 분석 결과 화면으로 이동합니다.
2. **분석 결과 확인** — 기술 스택, 폴더 구조, 주요 기능, 파일 역할, 분석 범위(제외된 파일과 사유)를 확인합니다.
3. **면접 시작** — 유형·난이도·질문 수·꼬리질문을 고르고 시작합니다. 질문은 한 번에 하나씩 나옵니다.
4. **답변 제출** — 최대 3,000자. 면접 중에는 판정과 점수를 보여 주지 않습니다.
5. **결과 확인** — 마지막 문항을 제출하면 평가가 자동으로 시작되고 결과 화면이 열립니다.
6. **면접 기록** — 사이드바의 "면접 기록"에서 지난 결과를 다시 볼 수 있습니다(AI를 다시 호출하지 않습니다).

## 테스트

```powershell
pytest
```

기본 테스트는 실제 GitHub·Gemini를 호출하지 않고 모의 응답만 사용하므로 API 키 없이 실행할 수 있습니다. 실제 API를 호출하는 테스트는 `@pytest.mark.live`로 분리되어 있으며 `RUN_LIVE_TESTS=1`일 때만 실행됩니다(호출 횟수와 비용을 확인한 뒤 실행하세요).

## 문제 해결

| 증상 | 확인할 것 |
| --- | --- |
| "AI 설정(API 키 또는 모델명)이 올바르지 않습니다" | `.env`의 `GEMINI_API_KEY`, `AI_MODEL`. `python scripts\check_env.py`로 설정 여부 확인 |
| "AI 서버가 응답하지 않거나 요청이 몰려 있습니다" | 잠시 후 다시 시도. 무료 등급 요청 한도에 걸렸을 수 있습니다 |
| "GitHub 요청 한도를 초과했습니다" | 안내된 시각 이후 다시 시도하거나 `GITHUB_TOKEN`을 설정 |
| "저장소를 찾을 수 없습니다" | 주소 형식(`https://github.com/소유자/저장소`)과 공개 저장소 여부 |
| "이번 면접의 AI 요청 한도에 도달했습니다" | 면접당 호출 상한(2N+6회)에 도달. 새 면접으로 진행 |
| "저장된 데이터를 불러오지 못했습니다" | 프로그램을 다시 실행. 계속되면 `data/app.db`를 백업한 뒤 확인 |
| 평가에 실패한 문항이 있음 | 결과 화면의 [평가 다시 시도] — 실패한 문항만 다시 평가합니다 |

## 한계

- 공개 저장소만 지원합니다. 단일 사용자, 텍스트 기반 면접입니다.
- 분석은 파일 수·크기 제한 안에서 수행되며, 분석 범위 탭에 제외된 파일과 사유가 표시됩니다. 민감정보 필터는 완전한 탐지를 보장하지 않아 의심 파일은 통째로 제외합니다.
- AI의 판정은 제공된 코드 조각에 근거한 참고용입니다. 코드에서 찾지 못한 내용은 "불일치"가 아니라 "판단 보류"로 처리합니다.

## 폴더 구조

```text
app.py            진입점과 내비게이션
pages/            화면: main, register, analysis, interview_setup, interview_run, result, history
services/         github_service, code_analyzer, code_retriever, ai_service(+providers),
                  question_service, interview_service, evaluation_service, scoring, project_service
database/         connection, models, repository (SQLite / SQLAlchemy)
schemas/          AI 응답 검증용 Pydantic 모델
prompts/v1/       기능별 프롬프트
utils/            file_filter, security_filter, validator, text, errors
scripts/          환경 점검과 개별 기능 확인용 스크립트
tests/            pytest (모의 응답 / live 분리)
docs/             설계 문서와 AI 협업 기록서
```
