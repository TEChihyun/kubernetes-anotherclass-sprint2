"""핵심 데이터 모델: SourceFile, Finding, Rule 베이스 클래스."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# 심각도 정렬/비교용 가중치
SEVERITY_ORDER = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, "INFO": 0}
SEVERITIES = tuple(SEVERITY_ORDER)

# 이 마커가 포함된 라인은 진단에서 제외한다 (오탐 억제용).
SUPPRESS_MARKER = "sss:ignore"


@dataclass
class SourceFile:
    """수집된 소스 파일 하나.

    lines      : 원본 라인 (보고서에 코드 조각으로 출력)
    scan_lines : 주석이 공백으로 치환된 라인 (패턴 매칭 대상)
    """

    path: Path
    language: str  # "c" | "cpp" | "java" | "manifest"
    lines: list[str] = field(default_factory=list)
    scan_lines: list[str] = field(default_factory=list)

    @property
    def display_path(self) -> str:
        return str(self.path)

    def snippet(self, line_no: int) -> str:
        if 1 <= line_no <= len(self.lines):
            return self.lines[line_no - 1].strip()
        return ""

    def is_suppressed(self, line_no: int) -> bool:
        if 1 <= line_no <= len(self.lines):
            return SUPPRESS_MARKER in self.lines[line_no - 1]
        return False


@dataclass
class Finding:
    """탐지 결과 한 건."""

    rule_id: str
    rule_name: str
    severity: str
    cwe: str
    file: str
    line: int
    code: str
    description: str
    recommendation: str

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "severity": self.severity,
            "cwe": self.cwe,
            "file": self.file,
            "line": self.line,
            "code": self.code,
            "description": self.description,
            "recommendation": self.recommendation,
        }


class Rule:
    """모든 Rule의 베이스 클래스.

    새 Rule 추가 방법: sss/rules/ 아래에 파이썬 파일을 만들고
    이 클래스를 상속한 뒤 클래스 속성과 patterns(또는 detect 오버라이드)만
    정의하면 Scanner가 자동으로 로드한다.

    patterns 항목은 정규식 문자열 하나 또는 (정규식, 추가설명) 튜플이다.
    languages 가 None 이면 모든 언어에 적용된다.
    """

    id: str = "SSC000"
    name: str = "Unnamed Rule"
    severity: str = "MEDIUM"
    cwe: str = ""
    description: str = ""
    recommendation: str = ""
    languages: set[str] | None = None
    patterns: list = []

    def __init__(self) -> None:
        if self.severity not in SEVERITY_ORDER:
            raise ValueError(f"{self.id}: invalid severity {self.severity!r}")
        self._compiled: list[tuple[re.Pattern, str]] = []
        for entry in self.patterns:
            if isinstance(entry, tuple):
                pattern, note = entry
            else:
                pattern, note = entry, ""
            self._compiled.append((re.compile(pattern), note))

    def applies_to(self, source: SourceFile) -> bool:
        return self.languages is None or source.language in self.languages

    def detect(self, source: SourceFile) -> list[Finding]:
        """기본 구현: 주석 제거된 라인에 대해 정규식 라인 매칭.

        문맥(여러 줄) 분석이 필요한 Rule은 이 메서드를 오버라이드한다.
        """
        findings: list[Finding] = []
        seen_lines: set[int] = set()
        for line_no, line in enumerate(source.scan_lines, start=1):
            if not line.strip() or line_no in seen_lines:
                continue
            for regex, note in self._compiled:
                if regex.search(line):
                    finding = self.make_finding(source, line_no, note)
                    if finding is not None:
                        findings.append(finding)
                        seen_lines.add(line_no)
                    break
        return findings

    def make_finding(
        self, source: SourceFile, line_no: int, note: str = ""
    ) -> Finding | None:
        if source.is_suppressed(line_no):
            return None
        description = self.description
        if note:
            description = f"{description} ({note})" if description else note
        return Finding(
            rule_id=self.id,
            rule_name=self.name,
            severity=self.severity,
            cwe=self.cwe,
            file=source.display_path,
            line=line_no,
            code=source.snippet(line_no),
            description=description,
            recommendation=self.recommendation,
        )
