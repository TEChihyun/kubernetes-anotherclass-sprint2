"""A01 Broken Access Control."""

from __future__ import annotations

import re

from sss.models import Finding, Rule, SourceFile

_MAPPING = re.compile(r"@(Request|Get|Post|Put|Delete|Patch)Mapping")
_AUTH_CHECK = re.compile(
    r"@(PreAuthorize|PostAuthorize|Secured|RolesAllowed|DenyAll|PermitAll)"
    r"|isAdmin\s*\(|hasRole|checkPermission|SecurityContext"
)


class AdminUrlExposureRule(Rule):
    id = "SSC-A01-001"
    name = "관리자 URL 노출"
    severity = "MEDIUM"
    cwe = "CWE-284"
    description = "관리자용 경로가 코드에 노출되어 있습니다. 접근 통제 없이 매핑된 경우 권한 상승으로 이어질 수 있습니다."
    recommendation = "관리자 경로에는 인증/인가 필터(@PreAuthorize, Security Filter 등)를 반드시 적용하고, 예측하기 어려운 경로와 네트워크 수준 접근 제한을 병행하십시오."
    languages = {"java"}
    patterns = [
        r"\"/(admin|manage|management|console)(/|\")",
    ]


class MissingAuthCheckRule(Rule):
    """엔드포인트 매핑 애너테이션 주변에 인가 체크가 보이지 않는 경우.

    라인 단위 휴리스틱이므로 오탐 가능성이 있다. 전역 SecurityConfig 로
    보호되는 프로젝트라면 --rule 옵션으로 이 Rule 을 제외하면 된다.
    """

    id = "SSC-A01-002"
    name = "권한 체크 없는 API 엔드포인트"
    severity = "LOW"
    cwe = "CWE-862"
    description = "엔드포인트 매핑 주변(위 5줄)에서 인가 체크 애너테이션을 찾을 수 없습니다."
    recommendation = "@PreAuthorize/@Secured 등 메서드 수준 인가를 적용하거나, SecurityConfig 에서 해당 경로가 보호되는지 확인하십시오."
    languages = {"java"}

    WINDOW = 5  # 매핑 애너테이션 위로 살펴볼 줄 수

    def detect(self, source: SourceFile) -> list[Finding]:
        findings: list[Finding] = []
        for line_no, line in enumerate(source.scan_lines, start=1):
            if not _MAPPING.search(line):
                continue
            start = max(0, line_no - 1 - self.WINDOW)
            context = source.scan_lines[start:line_no]
            if any(_AUTH_CHECK.search(ctx) for ctx in context):
                continue
            finding = self.make_finding(source, line_no)
            if finding:
                findings.append(finding)
        return findings
