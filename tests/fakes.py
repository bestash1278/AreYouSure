"""GitHub API 모의 응답 (외부 호출 없이 github_service를 테스트)."""
from __future__ import annotations

import base64
import json

import requests

SHA_COMMIT = "a" * 40
SHA_TREE = "b" * 40


def blob_sha(n: int) -> str:
    return f"{n:040x}"


class FakeResponse:
    def __init__(self, status: int = 200, data=None, headers: dict | None = None):
        self.status_code = status
        self._data = data
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}

    def json(self):
        if isinstance(self._data, (dict, list)):
            return self._data
        raise ValueError("not json")


class FakeSession:
    """경로 접미사 → 응답(또는 응답 목록, 예외)을 반환한다. 호출 기록을 남긴다."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.calls: list[dict] = []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append({"url": url, "headers": dict(headers or {}), "params": params})
        for suffix, value in self.routes.items():
            if url.endswith(suffix):
                if isinstance(value, list):
                    value = value.pop(0) if len(value) > 1 else value[0]
                if isinstance(value, Exception):
                    raise value
                return value
        return FakeResponse(404, {"message": "Not Found"})


def b64(text: str | bytes) -> str:
    raw = text.encode("utf-8") if isinstance(text, str) else text
    return base64.b64encode(raw).decode()


def repo_routes(files: dict[str, str | bytes], extra_tree: list[dict] | None = None, truncated: bool = False) -> dict:
    """owner/repo 저장소에 files(경로→내용)가 있는 것처럼 응답을 구성한다."""
    tree = []
    routes: dict = {
        "/repos/owner/repo": FakeResponse(200, {
            "full_name": "owner/repo", "html_url": "https://github.com/owner/repo",
            "default_branch": "main", "private": False, "description": "demo",
        }, {"x-ratelimit-remaining": "4999"}),
        "/repos/owner/repo/branches/main": FakeResponse(200, {
            "name": "main", "commit": {"sha": SHA_COMMIT, "commit": {"tree": {"sha": SHA_TREE}}},
        }),
    }
    for i, (path, content) in enumerate(files.items(), start=1):
        raw = content.encode("utf-8") if isinstance(content, str) else content
        sha = blob_sha(i)
        tree.append({"path": path, "type": "blob", "mode": "100644", "sha": sha, "size": len(raw)})
        routes[f"/git/blobs/{sha}"] = FakeResponse(200, {"encoding": "base64", "content": b64(raw), "size": len(raw)})
    tree.extend(extra_tree or [])
    routes[f"/git/trees/{SHA_TREE}"] = FakeResponse(200, {"sha": SHA_TREE, "tree": tree, "truncated": truncated})
    return routes


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


ConnectionErr = requests.ConnectionError
