"""GitHub REST API 연동 (08 API 명세서 2절, 4.1절).

- 공개 저장소만 다룬다. 저장소 코드나 명령은 실행하지 않는다.
- 분석 커밋은 기본 브랜치의 HEAD 커밋 SHA로 고정하고, 트리·파일은 그 커밋 기준으로 조회한다.
- 토큰은 Authorization 헤더에만 넣고 로그·예외 메시지에 남기지 않는다.
"""
from __future__ import annotations

import base64
import logging
import re
import time
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import quote

import requests

from schemas.github_schema import CommitRef, RepoInfo, RepoRef, TreeEntry, TreeResult
from utils.errors import (
    EmptyRepositoryError,
    ExternalServiceError,
    GitHubAuthError,
    GitHubRateLimitError,
    InvalidRepoUrlError,
    RepoNotFoundError,
)

logger = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "AreYouSure-interview"

_URL_RE = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/"
    r"(?P<repo>[A-Za-z0-9._-]{1,100}?)"
    r"(?:\.git)?/?$",
    re.IGNORECASE,
)


def parse_repo_url(url: str) -> RepoRef:
    """저장소 주소를 검증·정규화한다. /tree/... 등 하위 경로는 형식 오류로 처리한다."""
    text = (url or "").strip()
    match = _URL_RE.match(text)
    if not match:
        raise InvalidRepoUrlError("저장소 주소 형식 불일치")
    owner, repo = match.group("owner"), match.group("repo")
    if repo in {".", ".."} or owner.endswith("-"):
        raise InvalidRepoUrlError("저장소 이름 규칙 불일치")
    return RepoRef(owner=owner, repo=repo, normalized_url=f"https://github.com/{owner}/{repo}")


class GitHubClient:
    def __init__(
        self,
        token: str = "",
        session: requests.Session | None = None,
        timeout: tuple[float, float] = (10.0, 30.0),
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._session = session or requests.Session()
        self._headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": USER_AGENT,
        }
        if token:
            self._headers["Authorization"] = f"Bearer {token}"
        self._timeout = timeout
        self._max_retries = max_retries
        self._sleep = sleep
        self.request_count = 0
        self.rate_remaining: int | None = None

    # ---------- 공통 요청 ----------
    def _get(self, path: str, params: dict | None = None) -> requests.Response:
        url = f"{API_BASE}{path}"
        last_error = ""
        for attempt in range(self._max_retries + 1):
            try:
                resp = self._session.get(url, headers=self._headers, params=params, timeout=self._timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error = type(exc).__name__
                logger.warning("GitHub 연결 실패 %s (시도 %d)", path, attempt + 1)
                if attempt < self._max_retries:
                    self._sleep(2**attempt)
                    continue
                raise ExternalServiceError(f"GitHub 연결 실패: {last_error}") from None
            self.request_count += 1
            self._record_rate(resp)
            logger.info("GitHub GET %s -> %s", path, resp.status_code)
            if resp.status_code == 401:
                # 토큰 오류는 재시도해도 바뀌지 않는다. 토큰 값은 메시지에 넣지 않는다.
                raise GitHubAuthError("GitHub 인증 실패 HTTP 401")
            if self._is_rate_limited(resp):
                raise GitHubRateLimitError("GitHub 요청 한도 초과", reset_at=self._reset_time(resp))
            if resp.status_code >= 500:
                last_error = f"HTTP {resp.status_code}"
                if attempt < self._max_retries:
                    self._sleep(2**attempt)
                    continue
                raise ExternalServiceError(f"GitHub 서버 오류: {last_error}")
            return resp
        raise ExternalServiceError(f"GitHub 요청 실패: {last_error}")  # pragma: no cover

    def _record_rate(self, resp: requests.Response) -> None:
        remaining = resp.headers.get("x-ratelimit-remaining")
        if remaining is not None and remaining.isdigit():
            self.rate_remaining = int(remaining)

    @staticmethod
    def _is_rate_limited(resp: requests.Response) -> bool:
        if resp.status_code not in (403, 429):
            return False
        if resp.status_code == 429 or "retry-after" in resp.headers:
            return True
        return resp.headers.get("x-ratelimit-remaining") == "0"

    @staticmethod
    def _reset_time(resp: requests.Response) -> datetime | None:
        retry_after = resp.headers.get("retry-after")
        if retry_after and retry_after.isdigit():
            return datetime.fromtimestamp(time.time() + int(retry_after), tz=timezone.utc)
        reset = resp.headers.get("x-ratelimit-reset")
        if reset and reset.isdigit():
            return datetime.fromtimestamp(int(reset), tz=timezone.utc)
        return None

    @staticmethod
    def _json(resp: requests.Response) -> dict:
        try:
            data = resp.json()
        except ValueError:
            raise ExternalServiceError("GitHub 응답이 JSON이 아님") from None
        if not isinstance(data, dict):
            raise ExternalServiceError("GitHub 응답 형식 오류")
        return data

    # ---------- 엔드포인트 ----------
    def get_repository(self, ref: RepoRef) -> RepoInfo:
        resp = self._get(f"/repos/{ref.owner}/{ref.repo}")
        if resp.status_code in (403, 404):
            raise RepoNotFoundError(f"HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise ExternalServiceError(f"저장소 조회 HTTP {resp.status_code}")
        data = self._json(resp)
        if data.get("private"):
            raise RepoNotFoundError("비공개 저장소")
        full_name = data.get("full_name") or ref.full_name
        owner, _, repo = full_name.partition("/")
        default_branch = data.get("default_branch")
        if not default_branch:
            raise EmptyRepositoryError("기본 브랜치 없음")
        return RepoInfo(
            owner=owner,
            repo=repo,
            full_name=full_name,
            html_url=data.get("html_url") or f"https://github.com/{full_name}",
            default_branch=default_branch,
            description=data.get("description"),
            private=bool(data.get("private")),
        )

    def get_branch_head(self, info: RepoInfo, branch: str | None = None) -> CommitRef:
        """기본 브랜치 HEAD 커밋을 분석 커밋으로 고정한다."""
        branch = branch or info.default_branch
        resp = self._get(f"/repos/{info.owner}/{info.repo}/branches/{quote(branch, safe='')}")
        if resp.status_code in (404, 409):
            raise EmptyRepositoryError(f"브랜치 조회 HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise ExternalServiceError(f"브랜치 조회 HTTP {resp.status_code}")
        commit = self._json(resp).get("commit") or {}
        sha = commit.get("sha", "")
        tree_sha = ((commit.get("commit") or {}).get("tree") or {}).get("sha", "")
        try:
            return CommitRef(branch=branch, sha=sha, tree_sha=tree_sha)
        except ValueError:
            raise ExternalServiceError("커밋 SHA 형식 오류") from None

    def get_tree(self, info: RepoInfo, commit: CommitRef) -> TreeResult:
        resp = self._get(f"/repos/{info.owner}/{info.repo}/git/trees/{commit.tree_sha}", params={"recursive": "1"})
        if resp.status_code in (404, 409):
            raise EmptyRepositoryError(f"트리 조회 HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise ExternalServiceError(f"트리 조회 HTTP {resp.status_code}")
        data = self._json(resp)
        entries = []
        for item in data.get("tree") or []:
            if item.get("type") not in ("blob", "tree", "commit"):
                continue
            entries.append(
                TreeEntry(
                    path=item["path"],
                    type=item["type"],
                    mode=str(item.get("mode", "")),
                    sha=item.get("sha", ""),
                    size=item.get("size"),
                )
            )
        return TreeResult(entries=entries, truncated=bool(data.get("truncated")))

    def get_blob_text(self, info: RepoInfo, blob_sha: str) -> str | None:
        """blob을 UTF-8 텍스트로 반환한다. 바이너리·디코딩 실패는 None."""
        resp = self._get(f"/repos/{info.owner}/{info.repo}/git/blobs/{blob_sha}")
        if resp.status_code != 200:
            raise ExternalServiceError(f"파일 조회 HTTP {resp.status_code}")
        data = self._json(resp)
        if data.get("encoding") != "base64":
            return None
        try:
            raw = base64.b64decode(data.get("content", ""), validate=False)
        except (ValueError, TypeError):
            return None
        if b"\x00" in raw:
            return None
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return None
