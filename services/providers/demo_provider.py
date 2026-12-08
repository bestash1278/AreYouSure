"""API 키 없이 화면 흐름을 확인하기 위한 데모용 모의 제공자 (AI_PROVIDER=mock).

외부 AI를 호출하지 않고, 프롬프트에 들어 있는 코드 조각(chunk)만 읽어 규칙대로 응답 JSON을 만든다.
- 근거는 제공된 코드 조각의 실제 줄을 그대로 인용하므로 근거 검증(utils/validator)을 통과한다.
- 판정·점수는 답변 길이와 코드 식별자 언급 수로 정하는 단순 규칙이며, 실제 AI 평가가 아니다.
  화면의 요약·판정 이유·총평에 "데모 모드" 문구를 넣어 실제 결과와 구분되게 한다.
테스트에서 응답을 직접 지정하면(MockProvider 기능) 그 응답을 먼저 사용한다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from services.providers.base import AIRawResponse
from services.providers.mock_provider import MockProvider

DEMO_NOTE = "데모 모드(모의 응답): 실제 AI가 아닌 규칙 기반 응답입니다."

_HEADER = re.compile(r"^\[chunk_id: ([^\]]+)\] path: (.+) \(lines (\d+)-(\d+)\)$")
_LINE = re.compile(r"^\s*(\d+) \| ?(.*)$")
_SYMBOL = re.compile(
    r"\b(?:class|interface|enum|record|def|function)\s+([A-Za-z_]\w*)"
    r"|\b(?:public|private|protected|static|async)\s+[\w<>\[\], ?]*?\b([a-z_]\w*)\s*\(")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_COMMON = {"public", "private", "protected", "static", "final", "return", "class", "import", "package", "void",
           "String", "this", "new", "null", "true", "false", "const", "function", "self", "None", "def", "from"}

_LANG = {".java": "Java", ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".ts": "TypeScript",
         ".tsx": "TypeScript", ".kt": "Kotlin", ".go": "Go", ".cs": "C#", ".rb": "Ruby", ".php": "PHP"}
_TECH_HINTS = [  # (규칙 기반 후보 이름에 포함된 문자열, 표시 이름, 범주)
    ("springframework.boot", "Spring Boot", "FRAMEWORK"), ("spring-boot", "Spring Boot", "FRAMEWORK"),
    ("security", "Spring Security", "LIBRARY"), ("data-jpa", "Spring Data JPA", "LIBRARY"),
    ("mysql", "MySQL", "DATABASE"), ("postgresql", "PostgreSQL", "DATABASE"), ("h2", "H2", "DATABASE"),
    ("jjwt", "JWT (jjwt)", "LIBRARY"), ("lombok", "Lombok", "LIBRARY"), ("react", "React", "FRAMEWORK"),
    ("vite", "Vite", "TOOL"), ("axios", "Axios", "LIBRARY"), ("streamlit", "Streamlit", "FRAMEWORK"),
    ("django", "Django", "FRAMEWORK"), ("flask", "Flask", "FRAMEWORK"), ("express", "Express", "FRAMEWORK"),
]
_CATEGORY_BY_LABEL = {"프로젝트 구조": "STRUCTURE", "기술 스택": "TECH_STACK", "소스코드 이해도": "SOURCE_CODE",
                      "문제 해결": "PROBLEM_SOLVING"}
_QUESTION_TEMPLATES = {
    "SOURCE_CODE": ["{file}의 {sym}는 어떤 입력을 받아 어떤 순서로 처리하나요? 코드 흐름을 따라 설명해 주세요.",
                    "{sym}가 반환하거나 변경하는 값은 무엇이며, {file} 안에서 그 결과가 어디에 쓰이나요?"],
    "STRUCTURE": ["{file} 파일은 프로젝트 구조에서 어떤 계층을 맡고 있으며 다른 모듈과 어떻게 연결되나요?",
                  "요청이 들어왔을 때 {sym}를 거쳐 다음 단계로 넘어가는 흐름을 {file} 기준으로 설명해 주세요."],
    "TECH_STACK": ["{file}에서 {sym} 부분에 쓰인 기술이나 설정은 어떤 역할을 하며 왜 이 방식을 선택했나요?",
                   "{sym}에 사용한 라이브러리 기능이 내부적으로 어떻게 동작하는지 {file} 코드로 설명해 주세요."],
    "PROBLEM_SOLVING": ["{file}의 {sym}에 잘못된 입력이나 예외가 들어오면 어떻게 되며, 개선한다면 무엇을 바꾸겠나요?",
                        "트래픽이 늘었을 때 {sym}에서 생길 수 있는 문제와 {file}에서 손볼 곳을 설명해 주세요."],
}
_CATEGORIES = ["SOURCE_CODE", "STRUCTURE", "TECH_STACK", "PROBLEM_SOLVING"]


@dataclass
class _Chunk:
    chunk_id: str
    path: str
    start: int
    end: int
    lines: dict[int, str] = field(default_factory=dict)

    @property
    def file(self) -> str:
        return PurePosixPath(self.path).name

    def text(self) -> str:
        return "\n".join(self.lines.values())

    def symbol(self) -> str | None:
        for m in _SYMBOL.finditer(self.text()):
            name = m.group(1) or m.group(2)
            if name and name not in _COMMON:
                return name
        return None

    def window(self, around: int | None = None, size: int = 6) -> tuple[int, int, str] | None:
        """비어 있지 않은 줄이 있는 짧은 구간(시작, 끝, 원문)."""
        nums = sorted(self.lines)
        if around is not None and around in self.lines:
            return around, around, self.lines[around]
        for i, n in enumerate(nums):
            if self.lines[n].strip():
                part = [k for k in nums[i:i + size]]
                while part and not self.lines[part[-1]].strip():
                    part.pop()
                return part[0], part[-1], "\n".join(self.lines[k] for k in part)
        return None

    def evidence(self, why: str, around: int | None = None) -> dict | None:
        w = self.window(around)
        if w is None:
            return None
        a, b, code = w
        return {"chunk_id": self.chunk_id, "file_path": self.path, "start_line": a, "end_line": b,
                "code_excerpt": code, "explanation": why}

    def identifiers(self) -> list[str]:
        seen: list[str] = []
        for w in _IDENT.findall(self.text()):
            if w not in _COMMON and w not in seen:
                seen.append(w)
        return seen


def parse_chunks(prompt: str) -> list[_Chunk]:
    chunks: list[_Chunk] = []
    cur: _Chunk | None = None
    for raw in prompt.split("\n"):
        h = _HEADER.match(raw)
        if h:
            cur = _Chunk(h.group(1), h.group(2), int(h.group(3)), int(h.group(4)))
            chunks.append(cur)
            continue
        if cur is not None:
            m = _LINE.match(raw)
            if m and cur.start <= int(m.group(1)) <= cur.end:
                cur.lines[int(m.group(1))] = m.group(2)
            elif raw.strip():
                cur = None
    return [c for c in chunks if c.lines]


def _section(prompt: str, start: str, end: str) -> str:
    i = prompt.find(start)
    j = prompt.find(end, i + len(start)) if i >= 0 else -1
    return prompt[i + len(start):j].strip() if i >= 0 and j >= 0 else ""


def _after(prompt: str, label: str) -> str:
    m = re.search(re.escape(label) + r"\s*\n(.+?)(?:\n\n|\n\[)", prompt, re.S)
    return m.group(1).strip() if m else ""


class DemoProvider(MockProvider):
    """MockProvider와 같은 인터페이스. 지정된 응답이 없으면 규칙 기반 데모 응답을 만든다."""

    name = "mock"

    def __init__(self, responses: dict[str, list[str]] | None = None, model: str = "demo-mock"):
        super().__init__(responses, model)

    def generate_json(self, system_prompt: str, user_prompt: str, json_schema: dict,
                      timeout_s: int = 60) -> AIRawResponse:
        m = re.search(r"\[prompt:([a-z_]+)\]", user_prompt)
        name = m.group(1) if m else "default"
        if self._responses.get(name) or self._responses.get("default"):
            return super().generate_json(system_prompt, user_prompt, json_schema, timeout_s)
        self.calls.append({"name": name, "system": system_prompt, "user": user_prompt, "schema": json_schema})
        builder = {
            "project_analysis": self._analysis, "question_generation": self._questions,
            "follow_up_question": self._follow_up, "answer_evaluation": self._evaluation,
            "final_evaluation": self._final,
        }.get(name)
        data = builder(user_prompt) if builder else {}
        return AIRawResponse(text=json.dumps(data, ensure_ascii=False), model=self.model, latency_ms=0)

    # ---------- project_analysis ----------
    def _analysis(self, prompt: str) -> dict:
        chunks = parse_chunks(prompt)
        repo = (re.search(r"저장소: (.+)", prompt) or [None, "저장소"])[1].strip()
        techs: list[dict] = []
        names: set[str] = set()

        def add(name, category, ev):
            if ev and name not in names and len(techs) < 10:
                names.add(name)
                techs.append({"name": name, "category": category, "confidence": "MEDIUM", "evidence": [ev]})

        for line in _after(prompt, "[규칙 기반 기술 후보 (참고용)]").splitlines():
            mm = re.match(r"- (.+) \((.+) L(\d+)\)$", line.strip())
            if not mm:
                continue
            raw, path, no = mm.group(1).lower(), mm.group(2), int(mm.group(3))
            chunk = next((c for c in chunks if c.path == path and no in c.lines), None)
            hint = next(((n, cat) for key, n, cat in _TECH_HINTS if key in raw), None)
            if chunk and hint:
                add(hint[0], hint[1], chunk.evidence(f"{chunk.file} {no}줄에 선언되어 있습니다.", around=no))
        for c in chunks:
            lang = _LANG.get(PurePosixPath(c.path).suffix.lower())
            if lang:
                add(lang, "LANGUAGE", c.evidence(f"{c.file}이 {lang} 파일입니다."))

        code_chunks = [c for c in chunks if PurePosixPath(c.path).suffix.lower() in _LANG]
        features, used = [], set()
        for c in code_chunks:
            if c.path in used or len(features) >= 5:
                continue
            used.add(c.path)
            sym = c.symbol() or c.file
            features.append({"name": f"{PurePosixPath(c.path).stem} 관련 기능",
                             "description": f"{c.file}의 {sym}를 중심으로 동작하는 기능입니다. ({DEMO_NOTE})",
                             "evidence": [c.evidence(f"{sym}가 정의된 위치입니다.")]})
        roles, seen = [], set()
        for c in chunks:
            if c.path in seen or len(roles) >= 12:
                continue
            seen.add(c.path)
            roles.append({"file_path": c.path, "role": f"{c.file} 코드 (데모 응답: 자동 요약)",
                          "key_symbols": [s for s in [c.symbol()] if s]})
        return {
            "summary": f"{repo} 저장소의 제공된 코드 조각 {len(chunks)}개를 바탕으로 만든 데모 분석입니다. {DEMO_NOTE} "
                       "실제 분석을 보려면 AI_PROVIDER=gemini와 API 키를 설정하세요.",
            "tech_stack": techs, "features": features, "file_roles": roles,
            "unanalyzed_notes": [DEMO_NOTE],
        }

    # ---------- question_generation ----------
    def _questions(self, prompt: str) -> dict:
        chunks = parse_chunks(prompt)
        count = int((re.search(r"기본 질문 (\d+)개", prompt) or [None, "3"])[1])
        label = (re.search(r"- 면접 유형: (.+)", prompt) or [None, ""])[1].strip()
        fixed = _CATEGORY_BY_LABEL.get(label)
        by_file: list[_Chunk] = []
        chunks = sorted(chunks, key=lambda c: PurePosixPath(c.path).suffix.lower() not in _LANG)  # 소스 코드 우선
        for c in chunks:  # 서로 다른 파일 우선
            if all(c.path != x.path for x in by_file):
                by_file.append(c)
        pool = by_file + [c for c in chunks if c not in by_file]
        out = []
        for i in range(min(count, len(pool))):
            c = pool[i]
            cat = fixed or _CATEGORIES[i % 4]
            tpl = _QUESTION_TEMPLATES[cat][(i // 4) % 2 if not fixed else i % 2]
            sym = c.symbol() or f"{c.start}~{c.end}줄 코드"
            ids = c.identifiers()[:3]
            out.append({
                "plan_no": i + 1, "category": cat, "content": tpl.format(file=c.file, sym=sym),
                "intent": f"{c.file}의 {sym} 이해 확인 (데모 질문)",
                "expected_points": [f"{sym}의 역할"] + [f"{x} 사용 방식" for x in ids[:2]],
                "target_chunk_ids": [c.chunk_id], "related_files": [c.path],
            })
        return {"questions": out}

    # ---------- follow_up_question ----------
    def _follow_up(self, prompt: str) -> dict:
        answer = _section(prompt, "<<<ANSWER_START>>>", "<<<ANSWER_END>>>")
        remaining = int((re.search(r"\[남은 문항 수\] (\d+)", prompt) or [None, "0"])[1])
        chunks = parse_chunks(prompt)
        words = [w for w in re.findall(r"[A-Za-z_]\w{3,}|[가-힣]{2,}", answer) if w not in _COMMON]
        if remaining < 1 or not chunks or not words or len(answer) >= 200:
            return {"need_follow_up": False, "reason": "답변이 충분히 구체적이어서 다음 질문으로 넘어갑니다. (데모)",
                    "question": None}
        c, kw = chunks[0], words[0]
        sym = c.symbol() or c.file
        return {
            "need_follow_up": True,
            "reason": f"답변에서 '{kw}'를 언급했지만 구체적인 근거가 짧아 이어서 확인합니다. (데모)",
            "question": {
                "content": f"방금 답변에서 말한 '{kw}'가 {c.file}의 {sym} 코드에서 실제로 어떻게 나타나는지 짚어 주시고, "
                           "예외 상황에서는 어떻게 동작하는지도 설명해 주세요.",
                "intent": f"답변의 '{kw}'를 코드와 연결해 구체화 (데모 꼬리질문)",
                "expected_points": [f"{sym}의 실제 처리 흐름", "예외·경계 상황 처리"],
                "target_chunk_ids": [c.chunk_id], "related_files": [c.path],
            },
        }

    # ---------- answer_evaluation ----------
    def _evaluation(self, prompt: str) -> dict:
        answer = _section(prompt, "<<<ANSWER_START>>>", "<<<ANSWER_END>>>")
        chunks = parse_chunks(prompt)
        idents = [w for c in chunks[:3] for w in c.identifiers()]
        hits = sorted({w for w in idents if w.lower() in answer.lower()})
        n = len(answer.strip())
        if not chunks:
            verdict = "UNDETERMINED"
        elif n >= 120 and len(hits) >= 2:
            verdict = "MATCH"
        elif n >= 40 and hits:
            verdict = "PARTIAL"
        else:
            verdict = "MISMATCH"
        rate = {"MATCH": 0.85, "PARTIAL": 0.6, "MISMATCH": 0.3}.get(verdict)
        scores = {k: None for k in ("code_understanding", "technical_accuracy", "specificity", "problem_solving", "logic")}
        if rate is not None:
            for k, mx in (("code_understanding", 35), ("technical_accuracy", 25), ("specificity", 20),
                          ("problem_solving", 10), ("logic", 10)):
                scores[k] = round(mx * rate)
        ev = [e for e in (c.evidence(f"{c.file}에서 질문과 관련된 코드입니다. (데모)") for c in chunks[:2]) if e]
        missing = [w for w in idents if w not in hits][:2]
        sym = chunks[0].symbol() if chunks else None
        return {
            "verdict": verdict, "scores": scores,
            "reasoning": f"{DEMO_NOTE} 답변 {n}자, 코드 식별자 {len(hits)}개 언급({', '.join(hits[:3]) or '없음'})을 기준으로 판정했습니다.",
            "evidence": ev if verdict != "UNDETERMINED" else [],
            "correct_points": [f"{h}를 언급함" for h in hits[:3]],
            "missing_points": [f"{w}의 역할 설명" for w in missing],
            "incorrect_points": [],
            "model_answer": (f"(데모 예시) 이 코드는 {chunks[0].file}의 {sym or '해당 부분'}에서 처리됩니다. "
                             f"{', '.join(idents[:3]) or '관련 코드'}가 어떤 순서로 쓰이는지 코드 흐름을 따라 설명하고, "
                             "예외 상황에서의 동작까지 덧붙이면 더 좋은 답변이 됩니다." if chunks else "(데모) 근거 코드가 없습니다."),
            "weak_topics": [f"{w}" for w in missing[:1]] if verdict != "MATCH" else [],
        }

    # ---------- final_evaluation ----------
    def _final(self, prompt: str) -> dict:
        locs = [(m.group(1), int(m.group(2)), int(m.group(3))) for m in re.finditer(
            r'"file_path": "([^"]+)",\s*"start_line": (\d+),\s*"end_line": (\d+)', prompt)]
        weak = []
        if locs:
            f, a, b = locs[0]
            weak.append({"topic": f"{PurePosixPath(f).stem} 코드 흐름", "related_question_orders": [1],
                         "review_locations": [{"file_path": f, "start_line": a, "end_line": b}],
                         "advice": "해당 위치의 코드를 다시 읽고 처리 순서를 말로 설명해 보세요. (데모)"})
        return {
            "overall_feedback": f"{DEMO_NOTE} 점수와 판정은 답변 길이와 코드 식별자 언급 수로 정한 예시이며, 실제 이해도 평가가 아닙니다.",
            "strengths": ["질문마다 답변을 제출함 (데모)"],
            "weak_topics": weak,
        }
