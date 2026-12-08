"""GitHub 연동 DTO (08 API 명세서 4.1절)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RepoRef(_Frozen):
    owner: str
    repo: str
    normalized_url: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"


class RepoInfo(_Frozen):
    owner: str
    repo: str
    full_name: str
    html_url: str
    default_branch: str
    description: str | None = None
    private: bool = False


class CommitRef(_Frozen):
    branch: str
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    tree_sha: str = Field(pattern=r"^[0-9a-f]{40}$")


class TreeEntry(_Frozen):
    path: str
    type: Literal["blob", "tree", "commit"]
    mode: str
    sha: str
    size: int | None = None


class TreeResult(_Frozen):
    entries: list[TreeEntry]
    truncated: bool = False
