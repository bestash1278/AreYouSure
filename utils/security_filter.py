"""파일 내용의 비밀정보 패턴 검사 (06 시스템 아키텍처 설계서 7.2절).

- 하나라도 발견되면 파일 전체를 분석에서 제외한다(마스킹하지 않음).
- 결과에는 규칙 이름과 라인 번호만 담고, 발견한 값은 어디에도 남기지 않는다.
- 패턴 검사는 완전한 탐지를 보장하지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

CONFIG_SUFFIXES = (".yml", ".yaml", ".properties", ".toml", ".ini", ".cfg", ".conf", ".env", ".json", ".xml")

# (규칙 이름, 정규식) — 형식이 명확한 비밀값
_TOKEN_RULES = [
    ("PRIVATE_KEY", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("URL_CREDENTIALS", re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s:/@'\"]+:([^\s@/'\"]+)@", re.IGNORECASE)),
]
_KEYWORDS = r"(?:password|passwd|pwd|secret|secret[_-]?key|api[_-]?key|apikey|access[_-]?token|auth[_-]?token|client[_-]?secret|private[_-]?key|jwt[_-]?secret)"
# 설정 파일: key: value / key=value (따옴표 없어도 검사)
_CONFIG_ASSIGN = re.compile(
    rf"(?i)^[\s\"']*[\w.\-]*{_KEYWORDS}[\w.\-]*[\"']?\s*[:=]\s*[\"']?(?P<value>[^\s\"'#,]+)"
)
# 소스 코드: 키워드 변수에 문자열 리터럴을 직접 대입한 경우만 검사
_CODE_ASSIGN = re.compile(
    rf"(?i)\b[\w]*{_KEYWORDS}[\w]*\s*[:=]\s*[\"'](?P<value>[^\"'\s]{{4,}})[\"']"
)
_PLACEHOLDERS = {
    "changeme", "change_me", "password", "secret", "xxx", "xxxx", "****", "none", "null", "true", "false",
    "example", "your_password", "your-password", "yourpassword", "your_api_key", "todo", "dummy", "test",
}


_PLACEHOLDER_HINT = re.compile(r"(?i)^your[_-]|^my[_-]|placeholder|changeme|example|<[^>]+>|^x{3,}")


def _is_placeholder(value: str) -> bool:
    v = value.strip().strip("\"'")
    if not v:
        return True
    if v.startswith(("${", "{{", "<", "%(", "process.env", "os.environ", "System.getenv", "env(")):
        return True
    if v.lower() in _PLACEHOLDERS or len(set(v)) == 1:
        return True
    # 한글 등 비ASCII 문자가 든 값은 설명용 자리 표시로 본다 (예: "내_MySQL_비밀번호").
    # 실제 키·토큰은 ASCII로 구성된다.
    if any(not ch.isascii() for ch in v):
        return True
    if _PLACEHOLDER_HINT.search(v):
        return True
    return False


@dataclass
class ScanResult:
    findings: list[tuple[str, int]] = field(default_factory=list)  # (규칙 이름, 라인 번호)

    @property
    def is_clean(self) -> bool:
        return not self.findings

    def summary(self) -> str:
        """DB exclude_detail용 요약. 값은 포함하지 않는다."""
        rules = sorted({r for r, _ in self.findings})
        lines = sorted({n for _, n in self.findings})[:5]
        return f"{','.join(rules)} @L{','.join(map(str, lines))}"[:200]


def scan_text(path: str, text: str) -> ScanResult:
    name = PurePosixPath(path).name.lower()
    is_config = name.endswith(CONFIG_SUFFIXES) or name.startswith(".env")
    assign_re = _CONFIG_ASSIGN if is_config else _CODE_ASSIGN
    result = ScanResult()
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule, pattern in _TOKEN_RULES:
            m = pattern.search(line)
            if not m:
                continue
            if rule == "URL_CREDENTIALS" and _is_placeholder(m.group(1)):
                continue
            result.findings.append((rule, lineno))
        m = assign_re.search(line)
        if m and not _is_placeholder(m.group("value")):
            result.findings.append(("CREDENTIAL_ASSIGNMENT", lineno))
    return result
