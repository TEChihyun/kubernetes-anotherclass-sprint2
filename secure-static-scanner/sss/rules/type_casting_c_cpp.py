"""타입 캐스팅 진단 — C/C++ (Overflow / Truncation / Sign / Pointer)."""

from __future__ import annotations

import re

from sss.models import Finding, Rule, SourceFile


class NarrowingConversionRule(Rule):
    id = "SSC-TC-101"
    name = "축소 변환 (Narrowing Conversion)"
    severity = "MEDIUM"
    cwe = "CWE-197"
    description = "넓은 정수 타입이 좁은 타입으로 변환되어 상위 비트가 잘릴 수 있습니다 (Truncation)."
    recommendation = "변환 전 값의 범위를 검사하거나, 충분한 크기의 타입을 사용하십시오. C++ 은 중괄호 초기화(int8_t x{v})로 축소 변환을 컴파일 오류로 만들 수 있습니다."
    languages = {"c", "cpp"}
    patterns = [
        # char b = a;  /  short s = value;  (식별자 대입 = 잠재적 암시적 축소)
        (
            r"^\s*(signed\s+|unsigned\s+)?(char|short|int8_t|int16_t|uint8_t|uint16_t)\s+"
            r"\w+\s*=\s*[A-Za-z_]\w*\s*[;)]",
            "암시적 축소 대입 의심",
        ),
        # 명시적 축소 캐스트
        (r"\(\s*(signed\s+|unsigned\s+)?(char|short|int8_t|int16_t)\s*\)\s*[A-Za-z_(]", "명시적 축소 캐스트"),
    ]


class SizeTruncationRule(Rule):
    id = "SSC-TC-102"
    name = "size_t → int 절단"
    severity = "MEDIUM"
    cwe = "CWE-190"
    description = "strlen/size() 등 size_t 반환값을 int 에 담으면 64bit 환경에서 절단·부호 반전이 발생할 수 있습니다."
    recommendation = "size_t 또는 ssize_t 로 받으십시오. int 가 필요하면 INT_MAX 이하인지 검사 후 변환하십시오."
    languages = {"c", "cpp"}
    patterns = [
        r"\bint\s+\w+\s*=\s*(\w+(\.|->))?(strlen|wcslen|size|length)\s*\(",
    ]


class SignedUnsignedRule(Rule):
    id = "SSC-TC-103"
    name = "Signed/Unsigned 혼용"
    severity = "HIGH"
    cwe = "CWE-195"
    description = "음수가 unsigned 로 변환되면 거대한 양수가 되어(부호 반전) 길이 검사 우회·오버플로우로 이어질 수 있습니다."
    recommendation = "부호가 다른 타입 간 대입/비교를 피하고, 변환 전 음수 여부를 검사하십시오. 컴파일러 경고(-Wsign-conversion)를 활성화하십시오."
    languages = {"c", "cpp"}
    patterns = [
        (r"\(\s*unsigned(\s+(int|long|short|char))?\s*\)\s*-", "음수의 unsigned 캐스트"),
        (r"\bunsigned\s+(int|long|short|char)?\s*\w+\s*=\s*-", "unsigned 변수에 음수 대입"),
        (r"\bsize_t\s+\w+\s*=\s*-", "size_t 에 음수 대입"),
    ]


class PointerCastRule(Rule):
    """포인터 타입 간 캐스트. malloc/calloc/realloc 반환값 캐스트는 관용적이므로 제외."""

    id = "SSC-TC-104"
    name = "포인터 타입 캐스트"
    severity = "MEDIUM"
    cwe = "CWE-704"
    description = "호환되지 않는 포인터 타입으로의 캐스트는 정렬 위반·타입 혼동(Type Confusion)을 일으킬 수 있습니다."
    recommendation = "void* 경유 캐스트는 원래 타입으로만 되돌리고, C++ 은 static_cast/dynamic_cast 를 사용하십시오."
    languages = {"c", "cpp"}

    _CAST = re.compile(
        r"\(\s*(unsigned\s+|signed\s+)?(int|char|short|long|float|double|struct\s+\w+)\s*\*+\s*\)"
    )
    _ALLOC = re.compile(r"\b(malloc|calloc|realloc|alloca)\s*\(")

    def detect(self, source: SourceFile) -> list[Finding]:
        findings: list[Finding] = []
        for line_no, line in enumerate(source.scan_lines, start=1):
            if self._CAST.search(line) and not self._ALLOC.search(line):
                finding = self.make_finding(source, line_no)
                if finding:
                    findings.append(finding)
        return findings


class ReinterpretCastRule(Rule):
    id = "SSC-TC-105"
    name = "reinterpret_cast 사용"
    severity = "MEDIUM"
    cwe = "CWE-843"
    description = "reinterpret_cast 는 비트 재해석으로 타입 시스템을 우회하며 Type Confusion 의 대표 원인입니다."
    recommendation = "static_cast/dynamic_cast 로 대체 가능한지 검토하고, 불가피하면 std::bit_cast(C++20) 또는 memcpy 를 고려하십시오."
    languages = {"cpp"}
    patterns = [r"\breinterpret_cast\s*<"]


class CStyleCastRule(Rule):
    id = "SSC-TC-106"
    name = "C++ 에서 C 스타일 캐스트 사용"
    severity = "LOW"
    cwe = "CWE-704"
    description = "C 스타일 캐스트 (type)value 는 const 제거·재해석까지 묵시적으로 수행해 의도치 않은 변환을 숨깁니다."
    recommendation = "의도를 드러내는 static_cast / const_cast / dynamic_cast 를 사용하십시오."
    languages = {"cpp"}
    patterns = [
        r"\(\s*(unsigned\s+|signed\s+)?(int|char|short|long|float|double)\s*\)\s*[A-Za-z_(]",
    ]
