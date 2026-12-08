"""8단계 2번: GitHub API 연동 및 커밋 고정 (모의 응답)."""
import pytest

from services.github_service import GitHubClient, parse_repo_url
from tests.fakes import SHA_COMMIT, SHA_TREE, ConnectionErr, FakeResponse, FakeSession, b64, repo_routes
from utils.errors import (
    EmptyRepositoryError,
    ExternalServiceError,
    GitHubAuthError,
    GitHubRateLimitError,
    InvalidRepoUrlError,
    RepoNotFoundError,
)


def client_for(routes, token=""):
    session = FakeSession(routes)
    return GitHubClient(token=token, session=session, sleep=lambda s: None), session


# ---------- URL 검증 ----------
@pytest.mark.parametrize("url,owner,repo", [
    ("https://github.com/bestash1278/That-s-Mine", "bestash1278", "That-s-Mine"),
    ("  https://github.com/owner/repo/  ", "owner", "repo"),
    ("https://github.com/owner/repo.git", "owner", "repo"),
    ("http://www.github.com/owner/my.repo_1", "owner", "my.repo_1"),
    ("github.com/owner/repo", "owner", "repo"),
])
def test_parse_valid_urls(url, owner, repo):
    ref = parse_repo_url(url)
    assert (ref.owner, ref.repo) == (owner, repo)
    assert ref.normalized_url == f"https://github.com/{owner}/{repo}"


@pytest.mark.parametrize("url", [
    "", "   ", "https://gitlab.com/owner/repo", "https://github.com/owner",
    "https://github.com/owner/repo/tree/main", "https://github.com/-bad/repo",
    "https://github.com/owner/..", "not a url", "https://github.com/owner/repo?tab=readme",
])
def test_parse_invalid_urls(url):
    with pytest.raises(InvalidRepoUrlError):
        parse_repo_url(url)


# ---------- 저장소·커밋 고정 ----------
def test_repository_and_commit_pinning():
    client, session = client_for(repo_routes({"a.py": "print(1)"}))
    info = client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert info.default_branch == "main" and info.full_name == "owner/repo"
    commit = client.get_branch_head(info)
    assert commit.sha == SHA_COMMIT and commit.tree_sha == SHA_TREE and commit.branch == "main"
    tree = client.get_tree(info, commit)
    assert [e.path for e in tree.entries] == ["a.py"]
    assert session.calls[-1]["params"] == {"recursive": "1"}
    assert session.calls[-1]["url"].endswith(f"/git/trees/{SHA_TREE}")  # 고정된 커밋의 트리
    assert client.request_count == 3 and client.rate_remaining == 4999


def test_headers_and_token_not_in_errors():
    routes = {"/repos/owner/repo": FakeResponse(404, {"message": "Not Found"})}
    client, session = client_for(routes, token="ghp_SECRETTOKEN")
    with pytest.raises(RepoNotFoundError) as exc:
        client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    h = session.calls[0]["headers"]
    assert h["Authorization"] == "Bearer ghp_SECRETTOKEN"
    assert h["Accept"] == "application/vnd.github+json" and "X-GitHub-Api-Version" in h
    assert "SECRETTOKEN" not in str(exc.value) and "SECRETTOKEN" not in exc.value.user_message


def test_no_token_no_auth_header():
    client, session = client_for(repo_routes({"a.py": "x"}))
    client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert "Authorization" not in session.calls[0]["headers"]


def test_private_repo_rejected():
    routes = {"/repos/owner/repo": FakeResponse(200, {"full_name": "owner/repo", "default_branch": "main", "private": True})}
    client, _ = client_for(routes)
    with pytest.raises(RepoNotFoundError):
        client.get_repository(parse_repo_url("https://github.com/owner/repo"))


def test_rate_limit_403_not_retried():
    routes = {"/repos/owner/repo": FakeResponse(403, {"message": "rate limit"}, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1798000000"})}
    client, session = client_for(routes)
    with pytest.raises(GitHubRateLimitError) as exc:
        client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert len(session.calls) == 1
    assert exc.value.reset_at is not None and "이후 다시 시도" in exc.value.user_message


def test_forbidden_without_rate_limit_is_not_found():
    routes = {"/repos/owner/repo": FakeResponse(403, {"message": "Forbidden"}, {"x-ratelimit-remaining": "10"})}
    client, _ = client_for(routes)
    with pytest.raises(RepoNotFoundError):
        client.get_repository(parse_repo_url("https://github.com/owner/repo"))


def test_server_error_retried_then_success():
    ok = repo_routes({})["/repos/owner/repo"]
    routes = {"/repos/owner/repo": [FakeResponse(502), FakeResponse(503), ok]}
    client, session = client_for(routes)
    info = client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert info.full_name == "owner/repo" and len(session.calls) == 3


def test_server_error_exhausts_retries():
    routes = {"/repos/owner/repo": [FakeResponse(500)]}
    client, session = client_for(routes)
    with pytest.raises(ExternalServiceError):
        client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert len(session.calls) == 3  # 최초 1회 + 재시도 2회


def test_connection_error_retried():
    routes = {"/repos/owner/repo": [ConnectionErr("down")]}
    client, session = client_for(routes)
    with pytest.raises(ExternalServiceError):
        client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert len(session.calls) == 3


def test_empty_repository_branch_missing():
    routes = repo_routes({})
    routes["/repos/owner/repo/branches/main"] = FakeResponse(404, {"message": "Branch not found"})
    client, _ = client_for(routes)
    info = client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    with pytest.raises(EmptyRepositoryError):
        client.get_branch_head(info)


def test_invalid_commit_sha_rejected():
    routes = repo_routes({})
    routes["/repos/owner/repo/branches/main"] = FakeResponse(200, {"commit": {"sha": "xyz", "commit": {"tree": {"sha": "abc"}}}})
    client, _ = client_for(routes)
    info = client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    with pytest.raises(ExternalServiceError):
        client.get_branch_head(info)


def test_tree_truncated_flag_and_types():
    extra = [{"path": "lib", "type": "commit", "mode": "160000", "sha": "c" * 40}]
    client, _ = client_for(repo_routes({"src/A.java": "class A {}"}, extra_tree=extra, truncated=True))
    info = client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    tree = client.get_tree(info, client.get_branch_head(info))
    assert tree.truncated is True
    assert {e.type for e in tree.entries} == {"blob", "commit"}


def test_blob_text_utf8_binary_and_invalid():
    routes = repo_routes({"k.txt": "한글 내용\n둘째 줄", "bin.dat": b"\x89PNG\x00\x01", "latin.txt": "x"})
    routes["/git/blobs/" + f"{3:040x}"] = FakeResponse(200, {"encoding": "base64", "content": b64(b"\xff\xfe\xfa")})
    client, _ = client_for(routes)
    info = client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert client.get_blob_text(info, f"{1:040x}") == "한글 내용\n둘째 줄"
    assert client.get_blob_text(info, f"{2:040x}") is None  # NUL 바이트 → 바이너리
    assert client.get_blob_text(info, f"{3:040x}") is None  # UTF-8 아님


def test_invalid_token_401_reported_as_auth_error():
    routes = {"/repos/owner/repo": FakeResponse(401, {"message": "Bad credentials"})}
    client, session = client_for(routes, token="ghp_EXPIREDTOKEN")
    with pytest.raises(GitHubAuthError) as exc:
        client.get_repository(parse_repo_url("https://github.com/owner/repo"))
    assert len(session.calls) == 1  # 재시도하지 않음
    assert "GITHUB_TOKEN" in exc.value.user_message and "EXPIREDTOKEN" not in exc.value.user_message
