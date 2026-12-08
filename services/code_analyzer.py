"""코드 조각(청크) 분할, 심볼 추출, 매니페스트 기반 기술 후보, 분석 입력 구성
(06 아키텍처 설계서 4절, 09 프롬프트 설계서 2.3절).

- 외부 저장소 코드는 실행하지 않는다. Python은 ast.parse(구문 분석만), Java는 정규식으로 경계를 찾는다.
- chunk_id는 "{file_no}:{start}-{end}". file_no는 분석 안에서의 파일 순번(1부터)이다.
"""
from __future__ import annotations

import ast
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # project_service와의 순환 참조 방지
    from services.project_service import CollectedFile
    from utils.file_filter import Excluded

MAX_CHUNK_LINES = 120
MIN_CHUNK_LINES = 15
DEFAULT_CODE_BUDGET = 60_000  # 분석 프롬프트에 넣을 코드 최대 문자 수 (초기값)


@dataclass(frozen=True)
class Symbol:
    kind: str  # class / function / method
    name: str
    start: int
    end: int | None = None


@dataclass
class SourceDoc:
    file_no: int
    path: str
    language: str
    lines: list[str]
    symbols: list[Symbol] = field(default_factory=list)

    @property
    def line_count(self) -> int:
        return len(self.lines)


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    file_no: int
    path: str
    start: int
    end: int
    text: str  # 원문(라인 번호 없음)
    symbols: tuple[str, ...] = ()

    def render(self) -> str:
        body = "\n".join(f"{n:>4} | {line}" for n, line in enumerate(self.text.split("\n"), start=self.start))
        return f"[chunk_id: {self.chunk_id}] path: {self.path} (lines {self.start}-{self.end})\n{body}"


# ---------- 심볼 추출 ----------
def python_symbols(text: str) -> list[Symbol] | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    out: list[Symbol] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = min([node.lineno] + [d.lineno for d in node.decorator_list])
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            out.append(Symbol(kind, node.name, start, getattr(node, "end_lineno", None)))
            if isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        out.append(Symbol("method", f"{node.name}.{sub.name}", sub.lineno, getattr(sub, "end_lineno", None)))
    return out


_JAVA_TYPE = re.compile(r"^\s*(?:(?:public|protected|private|abstract|final|static|sealed)\s+)*(class|interface|enum|record)\s+([A-Z]\w*)")
_JAVA_METHOD = re.compile(
    r"^\s*(?:(?:public|protected|private|static|final|abstract|synchronized|default|native)\s+)+"
    r"(?:<[^>]+>\s+)?[\w<>\[\]?,.\s]*?\b([a-zA-Z_]\w*)\s*\([^;]*$"
)
_JAVA_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "new", "else", "try", "synchronized"}


def java_symbols(lines: list[str]) -> list[Symbol]:
    out: list[Symbol] = []
    for i, line in enumerate(lines, start=1):
        m = _JAVA_TYPE.match(line)
        if m:
            out.append(Symbol("class", m.group(2), i))
            continue
        m = _JAVA_METHOD.match(line)
        if m and m.group(1) not in _JAVA_KEYWORDS:
            out.append(Symbol("method", m.group(1), i))
    return out


def _with_leading_annotations(lines: list[str], start: int) -> int:
    """메서드 위의 어노테이션·주석 줄까지 같은 조각에 포함한다."""
    i = start - 1
    while i >= 1:
        s = lines[i - 1].strip()
        if s.startswith(("@", "*", "/**", "//", "/*")) or s.endswith("*/"):
            i -= 1
            continue
        break
    return i + 1


# ---------- 청크 분할 ----------
def _boundaries(doc: SourceDoc) -> list[int]:
    if doc.language == "python":
        starts = [s.start for s in doc.symbols if s.kind in ("class", "function")]
    elif doc.language == "java":
        starts = [_with_leading_annotations(doc.lines, s.start) for s in doc.symbols if s.kind == "method"]
    else:
        starts = []
    return sorted({1, *[s for s in starts if 1 <= s <= doc.line_count]})


def split_chunks(doc: SourceDoc) -> list[Chunk]:
    n = doc.line_count
    if n == 0:
        return []
    bounds = _boundaries(doc) + [n + 1]
    segments = [(bounds[i], bounds[i + 1] - 1) for i in range(len(bounds) - 1) if bounds[i] <= bounds[i + 1] - 1]
    # 너무 짧은 조각은 다음 조각과 합친다
    merged: list[list[int]] = []
    for start, end in segments:
        if merged and (merged[-1][1] - merged[-1][0] + 1) < MIN_CHUNK_LINES:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    # 너무 긴 조각은 나눈다
    final: list[tuple[int, int]] = []
    for start, end in merged:
        s = start
        while s <= end:
            e = min(end, s + MAX_CHUNK_LINES - 1)
            final.append((s, e))
            s = e + 1
    chunks = []
    for start, end in final:
        names = tuple(sym.name for sym in doc.symbols if start <= sym.start <= end)
        chunks.append(Chunk(f"{doc.file_no}:{start}-{end}", doc.file_no, doc.path, start, end,
                            "\n".join(doc.lines[start - 1:end]), names))
    return chunks


def build_docs(files: list[CollectedFile]) -> list[SourceDoc]:
    docs = []
    for no, f in enumerate(files, start=1):
        lines = [ln.rstrip() for ln in f.content.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
        if lines and lines[-1] == "":
            lines = lines[:-1]
        if f.language == "python":
            symbols = python_symbols("\n".join(lines)) or []
        elif f.language == "java":
            symbols = java_symbols(lines)
        else:
            symbols = []
        docs.append(SourceDoc(no, f.path, f.language, lines, symbols))
    return docs


# ---------- 규칙 기반 기술 후보 ----------
_GRADLE_DEP = re.compile(r"""^\s*(?:implementation|api|compileOnly|runtimeOnly|testImplementation|annotationProcessor|developmentOnly)\s*\(?\s*['"]([\w.\-]+):([\w.\-]+)""")
_GRADLE_PLUGIN = re.compile(r"""^\s*id\s*\(?\s*['"]([\w.\-]+)['"]\)?(?:\s+version\s+['"]([\w.\-]+)['"])?""")
_REQ = re.compile(r"^\s*([A-Za-z0-9_.\-]+)")


def rule_based_tech(docs: list[SourceDoc]) -> list[dict]:
    out: list[dict] = []

    def add(name: str, doc: SourceDoc, line: int):
        out.append({"name": name, "file": doc.path, "line": line})

    for doc in docs:
        name = PurePosixPath(doc.path).name.lower()
        if name in ("build.gradle", "build.gradle.kts"):
            for i, line in enumerate(doc.lines, start=1):
                m = _GRADLE_PLUGIN.match(line)
                if m:
                    add(m.group(1) + (f" {m.group(2)}" if m.group(2) else ""), doc, i)
                    continue
                m = _GRADLE_DEP.match(line)
                if m:
                    add(f"{m.group(1)}:{m.group(2)}", doc, i)
        elif name == "pom.xml":
            for i, line in enumerate(doc.lines, start=1):
                m = re.search(r"<artifactId>([\w.\-]+)</artifactId>", line)
                if m:
                    add(m.group(1), doc, i)
        elif name == "package.json":
            try:
                data = json.loads("\n".join(doc.lines))
            except ValueError:
                continue
            for section in ("dependencies", "devDependencies"):
                for dep, ver in (data.get(section) or {}).items():
                    line = next((i for i, l in enumerate(doc.lines, start=1) if f'"{dep}"' in l), 1)
                    add(f"{dep} {ver}", doc, line)
        elif name in ("requirements.txt",):
            for i, line in enumerate(doc.lines, start=1):
                if line.strip() and not line.strip().startswith("#"):
                    m = _REQ.match(line)
                    if m:
                        add(m.group(1), doc, i)
    return out


# ---------- 분석 입력 구성 ----------
def file_tree_text(paths: list[str], max_depth: int = 4) -> str:
    tree: dict = {}
    for p in sorted(paths):
        node = tree
        parts = p.split("/")
        for depth, part in enumerate(parts):
            if depth >= max_depth and depth < len(parts) - 1:
                node = node.setdefault("…", {})
                break
            node = node.setdefault(part, {})
    lines: list[str] = []

    def walk(node: dict, indent: int):
        for name in sorted(node):
            lines.append("  " * indent + name + ("/" if node[name] else ""))
            walk(node[name], indent + 1)

    walk(tree, 0)
    return "\n".join(lines)


def excluded_summary(excluded: list[Excluded], max_paths: int = 30) -> str:
    counts = Counter(e.reason for e in excluded)
    head = ", ".join(f"{k} {v}개" for k, v in counts.most_common()) or "없음"
    important = [e for e in excluded if e.reason in ("SENSITIVE_PATH", "SENSITIVE_CONTENT", "TOO_LARGE", "LIMIT_EXCEEDED")]
    listed = "\n".join(f"- {e.path} ({e.reason})" for e in important[:max_paths])
    return f"사유별: {head}\n{listed}".strip()


def select_chunks(docs: list[SourceDoc], budget: int = DEFAULT_CODE_BUDGET) -> tuple[list[Chunk], list[Chunk]]:
    """파일 우선순위(수집 순서)를 유지하며, 먼저 파일마다 첫 조각을 넣고 남는 예산으로 나머지 조각을 넣는다.
    반환: (제공 조각, 제공하지 못한 조각)"""
    per_file = [split_chunks(d) for d in docs]
    selected: list[Chunk] = []
    used = 0
    rest: list[Chunk] = []
    for chunks in per_file:  # 1차: 파일별 첫 조각
        if not chunks:
            continue
        c = chunks[0]
        size = len(c.render()) + 2
        if used + size <= budget:
            selected.append(c)
            used += size
        else:
            rest.append(c)
        rest.extend(chunks[1:])
    leftover: list[Chunk] = []
    for c in rest:  # 2차: 나머지 조각
        size = len(c.render()) + 2
        if c not in selected and used + size <= budget:
            selected.append(c)
            used += size
        elif c not in selected:
            leftover.append(c)
    order = {c.chunk_id: i for i, c in enumerate(ch for chunks in per_file for ch in chunks)}
    selected.sort(key=lambda c: order[c.chunk_id])
    return selected, leftover


def render_chunks(chunks: list[Chunk]) -> str:
    return "\n\n".join(c.render() for c in chunks)
