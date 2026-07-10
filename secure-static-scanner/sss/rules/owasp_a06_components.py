"""A06 Vulnerable and Outdated Components.

의존성 매니페스트(pom.xml, build.gradle, package.json, requirements.txt)에서
알려진 취약 버전의 라이브러리를 찾는다. 소규모 내장 DB 기반이며,
정밀한 SCA 가 필요하면 OWASP Dependency-Check 등과 병행을 권장한다.
"""

from __future__ import annotations

import re

from sss.models import Finding, Rule, SourceFile

# (아티팩트 이름, 취약 조건: 이 버전 미만, 참고 CVE)
# fixed 가 None 이면 모든 버전을 취약으로 본다.
KNOWN_VULNERABLE: list[tuple[str, str | None, str]] = [
    ("log4j-core", "2.17.1", "CVE-2021-44228 Log4Shell"),
    ("jackson-databind", "2.9.10.8", "CVE-2020-36518 외 역직렬화 다수"),
    ("struts2-core", "2.5.33", "CVE-2023-50164 외 RCE 다수"),
    ("commons-collections", "3.2.2", "CVE-2015-7501 역직렬화 RCE"),
    ("spring-web", "5.3.18", "CVE-2022-22965 Spring4Shell"),
    ("lodash", "4.17.21", "CVE-2021-23337 Prototype Pollution"),
    ("minimist", "1.2.6", "CVE-2021-44906"),
    ("pyyaml", "5.4", "CVE-2020-14343 임의 코드 실행"),
    ("django", "3.2.14", "CVE-2022-34265 SQL Injection"),
]


def _parse_version(text: str) -> tuple[int, ...] | None:
    text = text.strip().lstrip("^~=<>! ").split(" ")[0]
    parts = re.findall(r"\d+", text)
    if not parts:
        return None
    return tuple(int(p) for p in parts[:4])


def _is_vulnerable(version: str, fixed: str | None) -> bool:
    if fixed is None:
        return True
    have = _parse_version(version)
    need = _parse_version(fixed)
    if have is None or need is None:
        return False  # 버전을 못 읽으면 오탐 방지를 위해 통과
    return have < need


class VulnerableComponentRule(Rule):
    id = "SSC-A06-001"
    name = "알려진 취약 컴포넌트 사용"
    severity = "HIGH"
    cwe = "CWE-1104"
    description = "알려진 CVE 가 존재하는 버전의 라이브러리를 사용 중입니다."
    recommendation = "패치된 버전으로 업그레이드하십시오. 정밀 분석은 OWASP Dependency-Check / Trivy 병행을 권장합니다."
    languages = {"manifest"}

    def detect(self, source: SourceFile) -> list[Finding]:
        findings: list[Finding] = []
        pairs = self._extract(source)
        for line_no, artifact, version in pairs:
            for known, fixed, cve in KNOWN_VULNERABLE:
                if artifact.lower() != known:
                    continue
                if _is_vulnerable(version, fixed):
                    note = f"{artifact} {version} — {cve}, {fixed} 이상으로 업그레이드 필요"
                    finding = self.make_finding(source, line_no, note)
                    if finding:
                        findings.append(finding)
        return findings

    def _extract(self, source: SourceFile) -> list[tuple[int, str, str]]:
        """매니페스트 종류별로 (라인, 아티팩트, 버전) 목록을 뽑는다."""
        name = source.path.name
        pairs: list[tuple[int, str, str]] = []
        if name == "pom.xml":
            artifact = None
            artifact_line = 0
            for line_no, line in enumerate(source.lines, start=1):
                m = re.search(r"<artifactId>([^<]+)</artifactId>", line)
                if m:
                    artifact, artifact_line = m.group(1).strip(), line_no
                    continue
                m = re.search(r"<version>([^<$]+)</version>", line)
                if m and artifact and line_no - artifact_line <= 3:
                    pairs.append((line_no, artifact, m.group(1).strip()))
                    artifact = None
        elif name.startswith("build.gradle"):
            for line_no, line in enumerate(source.lines, start=1):
                m = re.search(r"['\"][\w.\-]+:([\w.\-]+):([\w.\-]+)['\"]", line)
                if m:
                    pairs.append((line_no, m.group(1), m.group(2)))
        elif name == "package.json":
            for line_no, line in enumerate(source.lines, start=1):
                m = re.search(r"\"([\w.\-@/]+)\"\s*:\s*\"([^\"]+)\"", line)
                if m:
                    pairs.append((line_no, m.group(1).split("/")[-1], m.group(2)))
        elif name == "requirements.txt":
            for line_no, line in enumerate(source.lines, start=1):
                m = re.match(r"\s*([\w.\-]+)\s*[=<>~!]=+\s*([\w.\-]+)", line)
                if m:
                    pairs.append((line_no, m.group(1), m.group(2)))
        return pairs
