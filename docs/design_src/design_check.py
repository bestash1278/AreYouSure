"""4~7단계 설계 문서의 내부 일관성 검사 (설계 검증용, 프로그램 구현이 아님).

1) prompts/v1 템플릿: 메타 정보, 선언 변수와 {{변수}} 사용 일치
2) 09 문서의 예시 JSON: 설계한 Pydantic 모델과 규칙으로 검증
3) 07 문서의 테이블 설계: SQLite DDL로 만들어 핵심 제약 동작 확인
4) 06 문서의 점수 재정규화 규칙: 05 문서 화면 예시 수치와 일치 확인
"""
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

BASE = Path(sys.argv[1])
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))


# ---------- 1. 프롬프트 템플릿 ----------
EXPECTED = {"common_system", "project_analysis", "question_generation",
            "follow_up_question", "answer_evaluation", "final_evaluation"}
files = {p.stem: p for p in (BASE / "prompts" / "v1").glob("*.txt")}
check("프롬프트 파일 6개 존재", set(files) == EXPECTED, sorted(files))
for name, path in files.items():
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    check(f"[{name}] 메타 정보 블록", m is not None)
    if not m:
        continue
    meta = dict(line.split(": ", 1) for line in m.group(1).splitlines())
    body = m.group(2)
    check(f"[{name}] name·version 일치", meta.get("name") == name and meta.get("version") == "v1")
    used = set(re.findall(r"\{\{(\w+)\}\}", body))
    declared = set(v.strip() for v in meta.get("variables", "").split(",") if v.strip())
    check(f"[{name}] 선언 변수 = 사용 변수", used == declared, f"선언만:{declared-used} 사용만:{used-declared}")
    if name not in ("common_system",):
        has_data = ("<<<REPOSITORY_DATA_START>>>" in body) or ("<<<RESULT_DATA_START>>>" in body)
        check(f"[{name}] 데이터 구분자 포함", has_data)


# ---------- 2. Pydantic 모델 (09 문서 3절 설계) ----------
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(Strict):
    chunk_id: str
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    code_excerpt: str = Field(min_length=1, max_length=2000)
    explanation: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def rng(self):
        if not (self.end_line >= self.start_line and self.end_line - self.start_line <= 40):
            raise ValueError("라인 범위 오류")
        if len(self.code_excerpt.splitlines()) > 20:
            raise ValueError("발췌 20줄 초과")
        return self


class TechItem(Strict):
    name: str
    category: Literal["LANGUAGE", "FRAMEWORK", "DATABASE", "LIBRARY", "TOOL", "INFRA"]
    confidence: Literal["HIGH", "MEDIUM", "LOW"]
    evidence: list[Evidence] = Field(min_length=1)


class Feature(Strict):
    name: str
    description: str
    evidence: list[Evidence] = Field(min_length=1)


class FileRole(Strict):
    file_path: str
    role: str
    key_symbols: list[str]


class ProjectAnalysisResult(Strict):
    summary: str
    tech_stack: list[TechItem]
    features: list[Feature] = Field(max_length=8)
    file_roles: list[FileRole] = Field(max_length=20)
    unanalyzed_notes: list[str]


class QuestionDraft(Strict):
    content: str = Field(min_length=10, max_length=400)
    intent: str
    expected_points: list[str] = Field(min_length=1, max_length=4)
    target_chunk_ids: list[str] = Field(min_length=1)
    related_files: list[str]


class PlannedQuestion(QuestionDraft):
    plan_no: int = Field(ge=1)
    category: Literal["STRUCTURE", "TECH_STACK", "SOURCE_CODE", "PROBLEM_SOLVING"]


class QuestionPlanResult(Strict):
    questions: list[PlannedQuestion] = Field(min_length=1)


class FollowUpResult(Strict):
    need_follow_up: bool
    reason: str
    question: QuestionDraft | None

    @model_validator(mode="after")
    def q(self):
        if self.need_follow_up != (self.question is not None):
            raise ValueError("need_follow_up과 question 불일치")
        return self


class Scores(Strict):
    code_understanding: int | None = Field(default=None, ge=0, le=35)
    technical_accuracy: int | None = Field(default=None, ge=0, le=25)
    specificity: int | None = Field(default=None, ge=0, le=20)
    problem_solving: int | None = Field(default=None, ge=0, le=10)
    logic: int | None = Field(default=None, ge=0, le=10)


class AnswerEvaluationResult(Strict):
    verdict: Literal["MATCH", "PARTIAL", "MISMATCH", "UNDETERMINED"]
    scores: Scores
    reasoning: str
    evidence: list[Evidence] = Field(max_length=3)
    correct_points: list[str]
    missing_points: list[str]
    incorrect_points: list[str]
    model_answer: str
    weak_topics: list[str] = Field(max_length=3)

    @model_validator(mode="after")
    def rules(self):
        vals = self.scores.model_dump().values()
        if self.verdict == "UNDETERMINED" and any(v is not None for v in vals):
            raise ValueError("판단 보류인데 점수 존재")
        if self.verdict == "MISMATCH" and not self.evidence:
            raise ValueError("불일치인데 근거 없음")
        return self


class ReviewLoc(Strict):
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class WeakTopic(Strict):
    topic: str
    related_question_orders: list[int]
    review_locations: list[ReviewLoc]
    advice: str


class FinalEvaluationResult(Strict):
    overall_feedback: str
    strengths: list[str] = Field(max_length=3)
    weak_topics: list[WeakTopic] = Field(max_length=5)


doc09 = (BASE / "docs" / "design_src" / "09_AI_프롬프트_설계서.md").read_text(encoding="utf-8")
blocks = [b for b in re.findall(r"```\n(.*?)```", doc09, re.S) if b.lstrip().startswith("{")]
models = [ProjectAnalysisResult, QuestionPlanResult, FollowUpResult, AnswerEvaluationResult, FinalEvaluationResult]
check("09 문서 예시 JSON 5개", len(blocks) == 5, len(blocks))
for block, model in zip(blocks, models):
    try:
        data = json.loads(block)
        model.model_validate(data)
        check(f"예시 → {model.__name__} 검증 통과", True)
    except (json.JSONDecodeError, ValidationError) as e:
        check(f"예시 → {model.__name__} 검증 통과", False, str(e)[:300])

# 규칙 위반 사례가 실제로 거부되는지
bad = json.loads(blocks[3])
bad["verdict"] = "UNDETERMINED"
try:
    AnswerEvaluationResult.model_validate(bad)
    check("판단 보류+점수 → 거부", False)
except ValidationError:
    check("판단 보류+점수 → 거부", True)
bad = json.loads(blocks[3]); bad["scores"]["code_understanding"] = 36
try:
    AnswerEvaluationResult.model_validate(bad); check("점수 범위 초과(36/35) → 거부", False)
except ValidationError:
    check("점수 범위 초과(36/35) → 거부", True)
bad = json.loads(blocks[3]); bad["extra"] = 1
try:
    AnswerEvaluationResult.model_validate(bad); check("스키마 외 필드 → 거부", False)
except ValidationError:
    check("스키마 외 필드 → 거부", True)
bad = json.loads(blocks[2]); bad["question"] = None
try:
    FollowUpResult.model_validate(bad); check("need_follow_up=true, question=null → 거부", False)
except ValidationError:
    check("need_follow_up=true, question=null → 거부", True)
check("JSON Schema 생성 가능(제공자 전달용)",
      all(isinstance(m.model_json_schema(), dict) for m in models))

# ---------- 3. SQLite DDL (07 문서) ----------
DDL = """
PRAGMA foreign_keys=ON;
CREATE TABLE project(id INTEGER PRIMARY KEY, github_url VARCHAR(300) NOT NULL, owner VARCHAR(100) NOT NULL,
 repo_name VARCHAR(100) NOT NULL, full_name VARCHAR(201) NOT NULL UNIQUE, default_branch VARCHAR(255) NOT NULL,
 description TEXT, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE analysis(id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
 commit_sha CHAR(40) NOT NULL, branch VARCHAR(255) NOT NULL,
 status VARCHAR(20) NOT NULL CHECK(status IN ('RUNNING','COMPLETED','FAILED')), error_code VARCHAR(50),
 tree_truncated BOOLEAN NOT NULL DEFAULT 0, total_file_count INTEGER NOT NULL DEFAULT 0,
 analyzed_file_count INTEGER NOT NULL DEFAULT 0, tech_stack_json JSON, features_json JSON, file_roles_json JSON,
 summary TEXT, limitations_json JSON, ai_model VARCHAR(100), prompt_version VARCHAR(20),
 started_at DATETIME NOT NULL, finished_at DATETIME, UNIQUE(project_id, commit_sha));
CREATE TABLE source_file(id INTEGER PRIMARY KEY, analysis_id INTEGER NOT NULL REFERENCES analysis(id) ON DELETE CASCADE,
 path VARCHAR(1000) NOT NULL, blob_sha CHAR(40), size_bytes INTEGER NOT NULL, language VARCHAR(30),
 status VARCHAR(20) NOT NULL CHECK(status IN ('INCLUDED','EXCLUDED')),
 exclude_reason VARCHAR(30) CHECK(status='INCLUDED' OR exclude_reason IS NOT NULL), exclude_detail VARCHAR(200),
 content TEXT, line_count INTEGER, symbols_json JSON, role_summary TEXT,
 UNIQUE(analysis_id, path), CHECK(status='INCLUDED' OR content IS NULL));
CREATE TABLE interview(id INTEGER PRIMARY KEY, analysis_id INTEGER NOT NULL REFERENCES analysis(id) ON DELETE CASCADE,
 interview_type VARCHAR(20) NOT NULL CHECK(interview_type IN ('STRUCTURE','TECH_STACK','SOURCE_CODE','PROBLEM_SOLVING','COMPREHENSIVE')),
 difficulty VARCHAR(10) NOT NULL CHECK(difficulty IN ('EASY','NORMAL','HARD')),
 total_questions INTEGER NOT NULL CHECK(total_questions IN (3,5,10,15)),
 follow_up_enabled BOOLEAN NOT NULL DEFAULT 1,
 status VARCHAR(20) NOT NULL CHECK(status IN ('IN_PROGRESS','EVALUATING','COMPLETED','EVALUATION_FAILED')),
 total_score INTEGER CHECK(total_score BETWEEN 0 AND 100), criteria_scores_json JSON, verdict_counts_json JSON,
 final_feedback_json JSON, ai_call_count INTEGER NOT NULL DEFAULT 0, ai_model VARCHAR(100), prompt_version VARCHAR(20),
 started_at DATETIME NOT NULL, finished_at DATETIME);
CREATE TABLE question(id INTEGER PRIMARY KEY, interview_id INTEGER NOT NULL REFERENCES interview(id) ON DELETE CASCADE,
 kind VARCHAR(10) NOT NULL CHECK(kind IN ('BASE','FOLLOW_UP')),
 status VARCHAR(10) NOT NULL CHECK(status IN ('PLANNED','ASKED','DROPPED')),
 order_no INTEGER CHECK(order_no >= 1), plan_no INTEGER,
 parent_question_id INTEGER REFERENCES question(id) ON DELETE CASCADE,
 category VARCHAR(20) NOT NULL, content TEXT NOT NULL, related_files_json JSON, target_chunks_json JSON,
 intent TEXT, expected_points_json JSON, follow_up_reason TEXT, normalized_text TEXT NOT NULL, asked_at DATETIME,
 UNIQUE(interview_id, order_no),
 CHECK(kind='FOLLOW_UP' OR parent_question_id IS NULL), CHECK(kind='BASE' OR parent_question_id IS NOT NULL),
 CHECK((status='ASKED') = (order_no IS NOT NULL)));
CREATE TABLE answer(id INTEGER PRIMARY KEY, question_id INTEGER NOT NULL UNIQUE REFERENCES question(id) ON DELETE CASCADE,
 content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 3000), char_count INTEGER NOT NULL,
 submit_token VARCHAR(64) NOT NULL UNIQUE, submitted_at DATETIME NOT NULL);
CREATE TABLE evaluation(id INTEGER PRIMARY KEY, answer_id INTEGER NOT NULL UNIQUE REFERENCES answer(id) ON DELETE CASCADE,
 status VARCHAR(10) NOT NULL CHECK(status IN ('DONE','FAILED')),
 verdict VARCHAR(15) CHECK(verdict IN ('MATCH','PARTIAL','MISMATCH','UNDETERMINED')),
 score_code_understanding INTEGER CHECK(score_code_understanding BETWEEN 0 AND 35),
 score_technical_accuracy INTEGER CHECK(score_technical_accuracy BETWEEN 0 AND 25),
 score_specificity INTEGER CHECK(score_specificity BETWEEN 0 AND 20),
 score_problem_solving INTEGER CHECK(score_problem_solving BETWEEN 0 AND 10),
 score_logic INTEGER CHECK(score_logic BETWEEN 0 AND 10),
 question_score INTEGER CHECK(question_score BETWEEN 0 AND 100), reasoning TEXT, evidence_json JSON,
 invalid_evidence_count INTEGER NOT NULL DEFAULT 0, original_verdict VARCHAR(15), missing_points_json JSON,
 incorrect_points_json JSON, model_answer TEXT, weak_topics_json JSON, error_code VARCHAR(50),
 ai_model VARCHAR(100), prompt_version VARCHAR(20), evaluated_at DATETIME NOT NULL,
 CHECK(verdict IS NOT 'UNDETERMINED' OR (score_code_understanding IS NULL AND score_technical_accuracy IS NULL
   AND score_specificity IS NULL AND score_problem_solving IS NULL AND score_logic IS NULL)));
"""
con = sqlite3.connect(":memory:")
con.executescript(DDL)
now = "2026-11-30 00:00:00"
con.execute("INSERT INTO project(id,github_url,owner,repo_name,full_name,default_branch) VALUES(1,'https://github.com/a/b','a','b','a/b','main')")
con.execute("INSERT INTO analysis(id,project_id,commit_sha,branch,status,started_at) VALUES(1,1,?, 'main','COMPLETED',?)", ("0"*40, now))
con.execute("INSERT INTO interview(id,analysis_id,interview_type,difficulty,total_questions,status,started_at) VALUES(1,1,'COMPREHENSIVE','NORMAL',5,'IN_PROGRESS',?)", (now,))
con.execute("INSERT INTO question(id,interview_id,kind,status,order_no,plan_no,category,content,normalized_text) VALUES(1,1,'BASE','ASKED',1,1,'SOURCE_CODE','q','q')")
con.execute("INSERT INTO answer(id,question_id,content,char_count,submit_token,submitted_at) VALUES(1,1,'a',1,'t1',?)", (now,))


def expect_fail(name, sql, params=()):
    try:
        con.execute(sql, params)
        check(name, False, "삽입이 허용됨")
    except sqlite3.IntegrityError as e:
        check(name, True, str(e))


expect_fail("DB: 같은 full_name 중복 등록 거부", "INSERT INTO project(github_url,owner,repo_name,full_name,default_branch) VALUES('x','a','b','a/b','main')")
expect_fail("DB: 같은 문항 답변 중복 저장 거부", "INSERT INTO answer(question_id,content,char_count,submit_token,submitted_at) VALUES(1,'b',1,'t2',?)", (now,))
con.execute("INSERT INTO question(id,interview_id,kind,status,order_no,category,content,normalized_text) VALUES(9,1,'BASE','ASKED',2,'X','q9','q9')")
expect_fail("DB: 빈 답변 거부", "INSERT INTO answer(question_id,content,char_count,submit_token,submitted_at) VALUES(9,'',0,'t9',?)", (now,))
expect_fail("DB: 3,001자 답변 거부", "INSERT INTO answer(question_id,content,char_count,submit_token,submitted_at) VALUES(9,?,3001,'t10',?)", ("가"*3001, now))
expect_fail("DB: 질문 수 7 거부", "INSERT INTO interview(analysis_id,interview_type,difficulty,total_questions,status,started_at) VALUES(1,'COMPREHENSIVE','NORMAL',7,'IN_PROGRESS',?)", (now,))
expect_fail("DB: 판단 보류에 점수 저장 거부", "INSERT INTO evaluation(answer_id,status,verdict,score_logic,evaluated_at) VALUES(1,'DONE','UNDETERMINED',5,?)", (now,))
expect_fail("DB: 배점 초과(36/35) 거부", "INSERT INTO evaluation(answer_id,status,verdict,score_code_understanding,evaluated_at) VALUES(1,'DONE','MATCH',36,?)", (now,))
expect_fail("DB: 부모 없는 꼬리질문 거부", "INSERT INTO question(interview_id,kind,status,category,content,normalized_text) VALUES(1,'FOLLOW_UP','PLANNED','X','q','q')")
expect_fail("DB: ASKED인데 order_no 없음 거부", "INSERT INTO question(interview_id,kind,status,category,content,normalized_text) VALUES(1,'BASE','ASKED','X','q','q')")
expect_fail("DB: 같은 출제 순서 중복 거부", "INSERT INTO question(interview_id,kind,status,order_no,category,content,normalized_text) VALUES(1,'BASE','ASKED',1,'X','q','q')")
expect_fail("DB: 제외 파일에 내용 저장 거부", "INSERT INTO source_file(analysis_id,path,size_bytes,status,exclude_reason,content) VALUES(1,'.env',10,'EXCLUDED','SENSITIVE_PATH','SECRET')")
expect_fail("DB: 없는 분석을 참조하는 면접 거부(FK)", "INSERT INTO interview(analysis_id,interview_type,difficulty,total_questions,status,started_at) VALUES(99,'COMPREHENSIVE','NORMAL',5,'IN_PROGRESS',?)", (now,))
con.execute("INSERT INTO question(interview_id,kind,status,plan_no,category,content,normalized_text) VALUES(1,'BASE','PLANNED',2,'X','q2','q2')")
con.execute("INSERT INTO question(interview_id,kind,status,plan_no,category,content,normalized_text) VALUES(1,'BASE','PLANNED',3,'X','q3','q3')")
check("DB: 미출제(PLANNED) 질문 여러 개 허용(order_no NULL)", True)
con.execute("INSERT INTO evaluation(answer_id,status,verdict,evaluated_at) VALUES(1,'DONE','UNDETERMINED',?)", (now,))
check("DB: 판단 보류 + 점수 NULL 허용", True)
con.execute("DELETE FROM project WHERE id=1")
left = con.execute("SELECT (SELECT count(*) FROM interview)+(SELECT count(*) FROM question)+(SELECT count(*) FROM evaluation)").fetchone()[0]
check("DB: 프로젝트 삭제 시 하위 데이터 연쇄 삭제", left == 0, left)

# ---------- 4. 점수 재정규화 (06 문서 6절) ----------
W = {"code": 35, "tech": 25, "spec": 20, "prob": 10, "logic": 10}


def overall(rates):
    avail = {k: v for k, v in rates.items() if v is not None}
    if not avail:
        return None
    return round(sum(W[k] * v for k, v in avail.items()) / sum(W[k] for k in avail) * 100)


ui = {"code": .68, "tech": .80, "spec": .60, "prob": None, "logic": .80}
check("점수: 05 문서 화면 예시(68/80/60/제외/80) → 종합 71점", overall(ui) == 71, overall(ui))
check("점수: 평가 가능 항목 없음 → 점수 없음", overall({k: None for k in W}) is None)
ev = json.loads(blocks[3])["scores"]
qs = [v for v in ev.values()]
mx = [35, 25, 20, 10, 10]
q_score = round(sum(v for v in qs if v is not None) / sum(m for v, m in zip(qs, mx) if v is not None) * 100)
check("점수: 09 문서 평가 예시 문항 점수 = 62", q_score == 62, q_score)

# ---------- 출력 ----------
ok = sum(1 for _, p, _ in results if p)
for name, p, d in results:
    print(("PASS " if p else "FAIL ") + name + (f"  ({d})" if (d and not p) else ""))
print(f"\n총 {len(results)}개 중 통과 {ok}, 실패 {len(results) - ok}")
sys.exit(0 if ok == len(results) else 1)
