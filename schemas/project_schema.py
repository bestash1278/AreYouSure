"""project_analysis 프롬프트 응답 스키마 (09 문서 4.1절)."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from schemas.common import Evidence, Strict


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
