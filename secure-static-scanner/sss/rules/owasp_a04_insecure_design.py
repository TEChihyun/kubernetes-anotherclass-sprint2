"""A04 Insecure Design (검증 없는 입력 사용, 위험한 C 함수)."""

from sss.models import Rule


class UnvalidatedInputRule(Rule):
    id = "SSC-A04-001"
    name = "검증 없는 사용자 입력 사용"
    severity = "LOW"
    cwe = "CWE-20"
    description = "요청 파라미터가 검증 없이 문자열 연결/파일 경로 등에 직접 사용됩니다."
    recommendation = "화이트리스트 기반 입력 검증(Bean Validation 등)을 적용하고, 파일 경로에는 정규화 후 기준 디렉터리 검사(Path Traversal 방지)를 수행하십시오."
    languages = {"java"}
    patterns = [
        (r"\+\s*request\.getParameter\s*\(", "입력값 문자열 연결"),
        (r"request\.getParameter\s*\([^)]*\)\s*\+", "입력값 문자열 연결"),
        (r"new\s+File\s*\([^)]*getParameter", "입력값으로 파일 경로 생성"),
    ]


class UnsafeCFunctionRule(Rule):
    id = "SSC-A04-002"
    name = "경계 검사 없는 C 함수 사용"
    severity = "HIGH"
    cwe = "CWE-120"
    description = "버퍼 크기를 검사하지 않는 함수는 버퍼 오버플로우로 이어질 수 있습니다."
    recommendation = "gets → fgets, strcpy/strcat → strncpy/strlcpy, sprintf → snprintf 로 교체하고 항상 버퍼 크기를 함께 전달하십시오."
    languages = {"c", "cpp"}
    patterns = [
        (r"\bgets\s*\(", "gets 는 사용 금지"),
        (r"\bstrcpy\s*\(", "길이 미검사 복사"),
        (r"\bstrcat\s*\(", "길이 미검사 연결"),
        (r"\bsprintf\s*\(", "크기 미지정 포맷"),
        (r"\bscanf\s*\([^)]*%s", "폭 미지정 %s"),
    ]
