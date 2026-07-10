"""A09 Security Logging and Monitoring Failures."""

from __future__ import annotations

import re

from sss.models import Finding, Rule, SourceFile

_EMPTY_CATCH = re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}")


class EmptyCatchRule(Rule):
    id = "SSC-A09-001"
    name = "예외 미기록 (빈 catch 블록)"
    severity = "MEDIUM"
    cwe = "CWE-778"
    description = "예외를 잡고 아무것도 기록하지 않아 보안 이벤트가 유실됩니다."
    recommendation = "최소한 로깅 프레임워크로 예외를 기록하고, 인증 실패 등 보안 이벤트는 감사 로그로 남기십시오."
    languages = {"cpp", "java"}

    def detect(self, source: SourceFile) -> list[Finding]:
        # 빈 catch 는 여러 줄에 걸칠 수 있으므로 전체 텍스트로 매칭한다.
        text = "\n".join(source.scan_lines)
        findings: list[Finding] = []
        for match in _EMPTY_CATCH.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            finding = self.make_finding(source, line_no)
            if finding:
                findings.append(finding)
        return findings


class SensitiveDataLoggingRule(Rule):
    id = "SSC-A09-002"
    name = "민감정보 로깅"
    severity = "MEDIUM"
    cwe = "CWE-532"
    description = "비밀번호/토큰 등 민감정보가 로그로 출력될 수 있습니다."
    recommendation = "민감정보는 로그에서 마스킹하거나 제외하십시오."
    languages = {"c", "cpp", "java"}
    patterns = [
        r"(?i)\b(println|printf|fprintf|log(ger)?\.(trace|debug|info|warn|error))"
        r"\s*\([^)]*\b(password|passwd|secret|token|credential)\b",
    ]
