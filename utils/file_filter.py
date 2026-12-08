"""경로·형식·크기·수량 기준 수집 대상 선별 (06 시스템 아키텍처 설계서 7.1절).

파일 내용은 보지 않는다(내용 검사는 security_filter). 제외 사유 코드는 07 DB 설계서
source_file.exclude_reason과 같다.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from schemas.github_schema import TreeEntry

# --- 제외 사유 코드 ---
SENSITIVE_PATH = "SENSITIVE_PATH"
SENSITIVE_CONTENT = "SENSITIVE_CONTENT"
TOO_LARGE = "TOO_LARGE"
BINARY = "BINARY"
BUILD_OR_DEPENDENCY = "BUILD_OR_DEPENDENCY"
UNSUPPORTED = "UNSUPPORTED"
LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
DECODE_ERROR = "DECODE_ERROR"

EXCLUDED_DIRS = {
    ".git", "node_modules", "venv", ".venv", "__pycache__", "build", "dist", "target", "out",
    ".gradle", ".idea", ".vscode", ".mvn", ".next", ".nuxt", "coverage", "vendor", "bin", "obj",
}
SENSITIVE_EXACT = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc", ".htpasswd"}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".crt", ".cer", ".der")
ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template"}
BINARY_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".svg", ".mp3", ".mp4", ".mov", ".avi",
    ".wav", ".pdf", ".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".jar", ".war", ".class", ".exe",
    ".dll", ".so", ".dylib", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".pyc", ".db", ".sqlite",
    ".docx", ".xlsx", ".pptx", ".hwp",
)
GENERATED_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "pipfile.lock", "gradlew", "gradlew.bat", "mvnw", "mvnw.cmd"}
GENERATED_SUFFIXES = (".min.js", ".min.css", ".map")

MANIFEST_NAMES = {
    "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts",
    "requirements.txt", "pyproject.toml", "setup.py", "setup.cfg", "package.json",
    "dockerfile", "docker-compose.yml", "docker-compose.yaml",
}
CONFIG_SUFFIXES = (".yml", ".yaml", ".properties", ".toml", ".ini", ".cfg", ".conf")
LANGUAGE_BY_SUFFIX = {
    ".java": "java", ".py": "python", ".kt": "kotlin", ".js": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".go": "go", ".c": "c", ".h": "c", ".cpp": "cpp",
    ".cs": "csharp", ".html": "html", ".css": "css", ".sql": "sql", ".vue": "vue", ".rb": "ruby",
    ".php": "php", ".swift": "swift", ".rs": "rust", ".scss": "css",
}
ENTRY_HINTS = ("application", "main", "app", "controller", "service", "config", "security", "router", "api")


@dataclass(frozen=True)
class Candidate:
    path: str
    sha: str
    size: int
    language: str
    priority: int


@dataclass(frozen=True)
class Excluded:
    path: str
    reason: str
    size: int | None = None
    detail: str = ""


@dataclass
class FilterResult:
    included: list[Candidate]
    excluded: list[Excluded]


def _classify(entry: TreeEntry, max_file_bytes: int) -> tuple[str | None, str, int]:
    """(제외 사유 또는 None, 언어, 우선순위)를 반환한다. 우선순위는 작을수록 먼저 수집."""
    path = PurePosixPath(entry.path)
    name = path.name.lower()
    parts = [p.lower() for p in path.parts[:-1]]

    if entry.type == "commit":
        return UNSUPPORTED, "", 9  # 서브모듈
    if entry.mode == "120000":
        return UNSUPPORTED, "", 9  # 심볼릭 링크
    if any(p in EXCLUDED_DIRS for p in parts):
        return BUILD_OR_DEPENDENCY, "", 9

    # 비밀정보 가능성이 큰 경로 (내용과 무관하게 제외)
    if name.startswith(".env") and name not in ENV_TEMPLATES:
        return SENSITIVE_PATH, "", 9
    if name in SENSITIVE_EXACT or name.startswith("id_rsa") or name.endswith(SENSITIVE_SUFFIXES):
        return SENSITIVE_PATH, "", 9
    stem = name.split(".")[0]
    if stem in ("credentials", "secrets", "secret"):
        return SENSITIVE_PATH, "", 9

    if name.endswith(BINARY_SUFFIXES):
        return BINARY, "", 9
    if name in GENERATED_NAMES or name.endswith(GENERATED_SUFFIXES):
        return BUILD_OR_DEPENDENCY, "", 9

    suffix = path.suffix.lower()
    if name in MANIFEST_NAMES:
        priority, language = 0, "config"
    elif name in ENV_TEMPLATES:
        priority, language = 2, "config"
    elif name.startswith("readme"):
        priority, language = 1, "markdown"
    elif suffix in CONFIG_SUFFIXES:
        priority, language = 2, "config"
    elif suffix in LANGUAGE_BY_SUFFIX:
        language = LANGUAGE_BY_SUFFIX[suffix]
        is_test = any(p in ("test", "tests", "__tests__") for p in parts) or "test" in name
        if is_test:
            priority = 5
        elif any(h in name for h in ENTRY_HINTS):
            priority = 3
        else:
            priority = 4
    else:
        return UNSUPPORTED, "", 9

    size = entry.size or 0
    if size > max_file_bytes:
        return TOO_LARGE, language, priority
    return None, language, priority


def select_files(entries: list[TreeEntry], max_files: int, max_file_bytes: int, max_total_bytes: int) -> FilterResult:
    included: list[Candidate] = []
    excluded: list[Excluded] = []
    candidates: list[Candidate] = []

    for entry in entries:
        if entry.type == "tree":
            continue  # 디렉터리 자체는 파일이 아님
        reason, language, priority = _classify(entry, max_file_bytes)
        if reason:
            excluded.append(Excluded(entry.path, reason, entry.size))
        else:
            candidates.append(Candidate(entry.path, entry.sha, entry.size or 0, language, priority))

    # 우선순위 → Java/Python 우선 → 얕은 경로 → 경로명 순으로 정렬해 상한 적용
    candidates.sort(key=lambda c: (c.priority, c.language not in ("java", "python"), c.path.count("/"), c.path))
    total = 0
    for cand in candidates:
        if len(included) >= max_files or total + cand.size > max_total_bytes:
            excluded.append(Excluded(cand.path, LIMIT_EXCEEDED, cand.size))
            continue
        included.append(cand)
        total += cand.size
    return FilterResult(included=included, excluded=excluded)
