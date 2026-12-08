"""프로젝트 등록·분석 흐름 조정 (06 시스템 아키텍처 설계서 5.1절).

현재 구현 범위(8단계 2~3번 항목): URL 검증 → 저장소 조회 → 커밋 고정 → 트리 조회 →
파일 선별 → 파일 수집 → 민감정보 검사. DB 저장·AI 분석은 이후 항목에서 연결한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from config import Settings
from schemas.github_schema import CommitRef, RepoInfo
from services.github_service import GitHubClient, parse_repo_url
from utils import file_filter
from utils.errors import NoAnalyzableFileError
from utils.file_filter import Excluded
from utils.security_filter import scan_text


@dataclass(frozen=True)
class CollectedFile:
    path: str
    blob_sha: str
    size: int
    language: str
    content: str

    @property
    def line_count(self) -> int:
        return len(self.content.splitlines())


@dataclass
class CollectionResult:
    repo: RepoInfo
    commit: CommitRef
    total_file_count: int
    tree_truncated: bool
    files: list[CollectedFile]
    excluded: list[Excluded]
    github_requests: int
    rate_remaining: int | None = None
    notes: list[str] = field(default_factory=list)


StepCallback = Callable[[str, str], None]  # (단계 이름, 상태 문구)


def _noop(step: str, status: str) -> None:
    pass


def collect_repository_files(
    url: str,
    settings: Settings,
    client: GitHubClient | None = None,
    on_step: StepCallback = _noop,
    repo: RepoInfo | None = None,
    commit: CommitRef | None = None,
) -> CollectionResult:
    limits = settings.limits
    client = client or GitHubClient(
        token=settings.github_token,
        timeout=(limits.github_connect_timeout, limits.github_read_timeout),
        max_retries=limits.github_max_retries,
    )

    if repo is None or commit is None:  # 등록 흐름에서 이미 조회했다면 다시 요청하지 않는다
        on_step("주소 확인", "진행")
        ref = parse_repo_url(url)
        on_step("저장소 접근", "진행")
        repo = client.get_repository(ref)
        on_step("분석 커밋 고정", "진행")
        commit = client.get_branch_head(repo)
    on_step("분석 커밋 고정", f"{commit.branch}@{commit.sha[:7]}")

    tree = client.get_tree(repo, commit)
    blobs = [e for e in tree.entries if e.type != "tree"]
    notes: list[str] = []
    if tree.truncated:
        notes.append("M-AN-03")
    max_files = settings.effective_max_files
    if not settings.has_github_token:
        notes.append(f"GITHUB_TOKEN 미설정: 수집 파일 상한 {max_files}개")

    selection = file_filter.select_files(
        tree.entries,
        max_files=max_files,
        max_file_bytes=limits.max_file_bytes,
        max_total_bytes=limits.max_total_bytes,
    )
    excluded = list(selection.excluded)
    files: list[CollectedFile] = []

    total = len(selection.included)
    for idx, cand in enumerate(selection.included, start=1):
        on_step("파일 수집·민감정보 검사", f"{idx}/{total}")
        text = client.get_blob_text(repo, cand.sha)
        if text is None:
            excluded.append(Excluded(cand.path, file_filter.DECODE_ERROR, cand.size))
            continue
        scan = scan_text(cand.path, text)
        if not scan.is_clean:
            excluded.append(Excluded(cand.path, file_filter.SENSITIVE_CONTENT, cand.size, scan.summary()))
            continue
        files.append(CollectedFile(cand.path, cand.sha, cand.size, cand.language, text))

    if not files:
        raise NoAnalyzableFileError("통과한 파일 없음")
    if excluded:
        notes.append("M-AN-01")

    return CollectionResult(
        repo=repo,
        commit=commit,
        total_file_count=len(blobs),
        tree_truncated=tree.truncated,
        files=files,
        excluded=excluded,
        github_requests=client.request_count,
        rate_remaining=client.rate_remaining,
        notes=notes,
    )


# ---------- 8단계 5번: 프로젝트 분석 (06 문서 5.1절 10~12단계) ----------
@dataclass
class AnalyzedItem:
    kind: str  # tech / feature
    name: str
    detail: dict
    evidence: list  # 검증 통과한 Evidence
    invalid: list  # (사유, Evidence) — 10단계 분석용으로 함께 저장

    @property
    def invalid_reasons(self) -> list[str]:
        return [r for r, _ in self.invalid]

    @property
    def status(self) -> str:
        return "확인" if self.evidence else "판단 보류"


@dataclass
class AnalysisOutcome:
    summary: str
    tech_stack: list[AnalyzedItem]
    features: list[AnalyzedItem]
    file_roles: list[dict]
    unanalyzed_notes: list[str]
    rule_based_tech: list[dict]
    docs: list
    provided_chunks: list
    leftover_chunk_count: int
    code_chars: int
    evidence_stats: dict[str, int]
    ai_meta: object


def analyze_project(collection: CollectionResult, ai, budget=None, code_budget: int | None = None) -> AnalysisOutcome:
    """수집 결과로 청크를 만들고 project_analysis를 호출한 뒤 근거를 실제 코드와 대조한다."""
    from collections import Counter

    from schemas.project_schema import ProjectAnalysisResult
    from services import code_analyzer as ca
    from utils.validator import EvidenceSnapshot, verify

    docs = ca.build_docs(collection.files)
    provided, leftover = ca.select_chunks(docs, code_budget or ca.DEFAULT_CODE_BUDGET)
    code_text = ca.render_chunks(provided)
    rule_tech = ca.rule_based_tech(docs)
    rule_text = "\n".join(f"- {t['name']} ({t['file']} L{t['line']})" for t in rule_tech[:80]) or "없음"

    variables = {
        "repo_full_name": collection.repo.full_name,
        "commit_sha": collection.commit.sha,
        "file_tree": ca.file_tree_text([d.path for d in docs]),
        "excluded_summary": ca.excluded_summary(collection.excluded),
        "rule_based_tech": rule_text,
        "code_chunks": code_text,
    }
    result = ai.run("project_analysis", variables, ProjectAnalysisResult, budget=budget)
    data: ProjectAnalysisResult = result.data

    snap = EvidenceSnapshot(docs, provided)
    stats: Counter = Counter()

    def check(kind: str, name: str, detail: dict, evidence: list) -> AnalyzedItem:
        valid, invalid = [], []
        for ev in evidence:
            res = verify(ev, snap)
            stats[res.reason] += 1
            if res.valid:
                valid.append(ev)
            else:
                invalid.append((res.reason, ev))
        return AnalyzedItem(kind, name, detail, valid, invalid)

    techs = [check("tech", t.name, {"category": t.category, "confidence": t.confidence}, t.evidence) for t in data.tech_stack]
    feats = [check("feature", f.name, {"description": f.description}, f.evidence) for f in data.features]
    roles = [r.model_dump() for r in data.file_roles if snap.has_file(r.file_path)]
    dropped_roles = len(data.file_roles) - len(roles)

    notes = list(data.unanalyzed_notes)
    if leftover:
        notes.append(f"입력량 제한으로 코드 조각 {len(leftover)}개를 AI 분석에 제공하지 못함")
    if dropped_roles:
        notes.append(f"수집되지 않은 파일을 가리킨 파일 역할 {dropped_roles}건 제외")

    return AnalysisOutcome(
        summary=data.summary, tech_stack=techs, features=feats, file_roles=roles,
        unanalyzed_notes=notes, rule_based_tech=rule_tech, docs=docs, provided_chunks=provided,
        leftover_chunk_count=len(leftover), code_chars=len(code_text), evidence_stats=dict(stats),
        ai_meta=result.meta,
    )


# ---------- 8단계 6번: DB 연결 흐름 (06 문서 5.1절, 05 문서 S02·S03) ----------
def _collection_from_db(parts: dict) -> CollectionResult:
    from utils.file_filter import Excluded as _Excluded

    p = parts["project"]
    repo = RepoInfo(owner=p["owner"], repo=p["repo"], full_name=p["full_name"], html_url=p["html_url"],
                    default_branch=p["default_branch"], description=p["description"])
    commit = CommitRef.model_construct(branch=parts["branch"], sha=parts["commit_sha"], tree_sha=parts["commit_sha"])
    files = [CollectedFile(path, sha, size, lang, content) for path, sha, size, lang, content in parts["included"]]
    excluded = [_Excluded(path, reason, size, detail) for path, reason, size, detail in parts["excluded"]]
    return CollectionResult(repo, commit, parts["total_file_count"], parts["tree_truncated"], files, excluded, 0)


def register_and_analyze(url: str, settings: Settings, db, ai, client: GitHubClient | None = None,
                         on_step: StepCallback = _noop) -> int:
    """저장소 등록 → 수집 → 수집 결과 저장 → AI 분석 → 결과 저장. 성공 시 analysis_id를 반환한다.

    - 같은 저장소가 이미 있으면 GitHub 요청 없이 DuplicateProjectError(project_id).
    - 분석 실패 시 analysis는 FAILED로 남고, 수집 파일이 저장되어 있으면 retry_analysis로 GitHub 없이 재시도한다.
    """
    from database import repository as repo_db
    from services.ai_service import CallBudget
    from services.code_analyzer import build_docs
    from utils.errors import AppError, DuplicateProjectError

    ref = parse_repo_url(url)
    existing = repo_db.find_project_id(db, ref.full_name)
    if existing is not None:
        raise DuplicateProjectError("이미 등록된 저장소", project_id=existing)

    limits = settings.limits
    client = client or GitHubClient(token=settings.github_token,
                                    timeout=(limits.github_connect_timeout, limits.github_read_timeout),
                                    max_retries=limits.github_max_retries)
    on_step("주소 확인", "진행")
    on_step("저장소 접근", "진행")
    info = client.get_repository(ref)
    if repo_db.find_project_id(db, info.full_name) is not None:  # 이름이 바뀐 저장소의 중복 등록 방지
        raise DuplicateProjectError("이미 등록된 저장소", project_id=repo_db.find_project_id(db, info.full_name))
    on_step("분석 커밋 고정", "진행")
    commit = client.get_branch_head(info)
    project_id, analysis_id = repo_db.create_project_with_analysis(db, info, commit)
    try:
        collection = collect_repository_files(url, settings, client, on_step, repo=info, commit=commit)
        on_step("수집 결과 저장", "진행")
        repo_db.save_collection(db, analysis_id, collection, build_docs(collection.files))
        on_step("AI 분석", "진행")
        outcome = analyze_project(collection, ai, budget=CallBudget(limit=2))
        on_step("근거 검증·저장", "진행")
        repo_db.save_analysis_result(db, analysis_id, outcome)
    except AppError as exc:
        repo_db.mark_analysis_failed(db, analysis_id, exc.code, exc.detail)
        raise
    except BaseException as exc:  # 예상하지 못한 오류·화면 재실행에 의한 중단도 RUNNING으로 남기지 않는다
        repo_db.mark_analysis_failed(db, analysis_id, "M-NET-01", f"처리 중단: {type(exc).__name__}")
        raise
    return analysis_id


def retry_analysis(analysis_id: int, db, ai, on_step: StepCallback = _noop) -> int:
    """저장된 수집 파일로 AI 분석만 다시 수행한다(같은 커밋, GitHub 요청 없음)."""
    from database import repository as repo_db
    from services.ai_service import CallBudget
    from utils.errors import AppError, NoAnalyzableFileError

    parts = repo_db.load_collection_parts(db, analysis_id)
    if not parts["included"]:
        raise NoAnalyzableFileError("저장된 수집 파일 없음 — 등록부터 다시 수행 필요")
    collection = _collection_from_db(parts)
    repo_db.mark_analysis_running(db, analysis_id)
    try:
        on_step("AI 분석", "진행")
        outcome = analyze_project(collection, ai, budget=CallBudget(limit=2))
        repo_db.save_analysis_result(db, analysis_id, outcome)
    except AppError as exc:
        repo_db.mark_analysis_failed(db, analysis_id, exc.code, exc.detail)
        raise
    except BaseException as exc:
        repo_db.mark_analysis_failed(db, analysis_id, "M-NET-01", f"처리 중단: {type(exc).__name__}")
        raise
    return analysis_id
