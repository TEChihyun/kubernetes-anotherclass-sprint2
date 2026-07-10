"""타입 캐스팅 진단 — Java (Down Casting / Number Conversion / Unboxing)."""

from __future__ import annotations

import re

from sss.models import Finding, Rule, SourceFile

# (Dog) obj  형태의 참조형 다운캐스트. 제네릭·애너테이션 제외를 위해 단순 식별자만.
_DOWNCAST = re.compile(r"\(\s*([A-Z]\w+)\s*\)\s*([a-z_]\w*)")
# 참조형처럼 보이지만 캐스트가 아닌/무해한 것들
_EXCLUDE_TYPES = {
    "Object",  # 업캐스트
    "Override", "Test", "Deprecated", "SuppressWarnings",  # 애너테이션 오인 방지
}


class DownCastingRule(Rule):
    id = "SSC-TC-201"
    name = "instanceof 검사 없는 다운캐스팅"
    severity = "MEDIUM"
    cwe = "CWE-704"
    description = "타입 확인 없이 다운캐스팅하면 런타임에 ClassCastException 이 발생할 수 있습니다."
    recommendation = "캐스트 전에 instanceof 로 검사하거나, 패턴 매칭(if (obj instanceof Dog dog)) 또는 제네릭 설계를 사용하십시오."
    languages = {"java"}

    WINDOW = 3  # 캐스트 위로 instanceof 를 찾아볼 줄 수

    def detect(self, source: SourceFile) -> list[Finding]:
        findings: list[Finding] = []
        for line_no, line in enumerate(source.scan_lines, start=1):
            match = _DOWNCAST.search(line)
            if not match:
                continue
            type_name = match.group(1)
            if type_name in _EXCLUDE_TYPES:
                continue
            start = max(0, line_no - 1 - self.WINDOW)
            context = "\n".join(source.scan_lines[start:line_no])
            if re.search(rf"instanceof\s+{re.escape(type_name)}\b", context):
                continue
            finding = self.make_finding(source, line_no, f"({type_name}) 캐스트")
            if finding:
                findings.append(finding)
        return findings


class NumberNarrowingRule(Rule):
    id = "SSC-TC-202"
    name = "숫자 축소 변환 (Precision Loss / Truncation)"
    severity = "MEDIUM"
    cwe = "CWE-681"
    description = "double→int, long→int 등 축소 캐스트는 소수부 유실·오버플로우 시 잘못된 값을 만듭니다."
    recommendation = "Math.toIntExact(long) 처럼 범위를 검사하는 API 를 사용하거나, 변환 전 범위를 확인하십시오."
    languages = {"java"}
    patterns = [
        (r"\(\s*(int|short|byte|char|float)\s*\)\s*[A-Za-z_(]", "명시적 축소 캐스트"),
        (r"\.intValue\s*\(\s*\)", "Long/Double → int 변환 — 범위 확인 필요"),
    ]


class UnboxingNullRule(Rule):
    id = "SSC-TC-203"
    name = "Wrapper 자동 언박싱 NPE 위험"
    severity = "LOW"
    cwe = "CWE-476"
    description = "Integer/Long 등 Wrapper 가 null 인 상태에서 기본형으로 자동 언박싱되면 NullPointerException 이 발생합니다."
    recommendation = "언박싱 전에 null 검사를 하거나 Optional / 기본값(Objects.requireNonNullElse)을 사용하십시오."
    languages = {"java"}
    patterns = [
        # int x = map.get(...);  — 컬렉션 조회 결과의 즉시 언박싱
        (
            r"\b(int|long|double|float|short|byte|boolean)\s+\w+\s*=\s*\w+\.get\w*\(",
            "컬렉션/게터 반환값 즉시 언박싱",
        ),
    ]
