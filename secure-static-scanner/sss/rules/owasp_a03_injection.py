"""A03 Injection (SQL / OS Command / LDAP / XPath)."""

from sss.models import Rule


class SqlInjectionRule(Rule):
    id = "SSC-A03-001"
    name = "SQL Injection"
    severity = "HIGH"
    cwe = "CWE-89"
    description = "사용자 입력값이 SQL 문자열에 직접 연결되거나, 파라미터 바인딩 없는 Statement 가 사용됩니다."
    recommendation = "PreparedStatement(또는 파라미터 바인딩)를 사용하고 문자열 연결로 쿼리를 만들지 마십시오."
    languages = {"c", "cpp", "java"}
    patterns = [
        (r"\.createStatement\s*\(", "Statement 직접 생성"),
        (
            r"\.(executeQuery|executeUpdate|execute)\s*\([^)]*\+",
            "쿼리 인자에 문자열 연결",
        ),
        (
            r"\"[^\"]*\b(SELECT|INSERT|UPDATE|DELETE)\b[^\"]*\"\s*\+",
            "SQL 리터럴 + 문자열 연결",
        ),
        (
            r"\b(sprintf|snprintf|strcat)\s*\([^)]*\b(SELECT|INSERT|UPDATE|DELETE)\b",
            "C 문자열 함수로 쿼리 조립",
        ),
    ]


class OsCommandInjectionRule(Rule):
    id = "SSC-A03-002"
    name = "OS Command Injection"
    severity = "HIGH"
    cwe = "CWE-78"
    description = "외부 입력이 섞일 수 있는 OS 명령 실행 API 가 사용됩니다."
    recommendation = "가능하면 명령 실행을 피하고, 불가피하면 인자를 배열로 분리한 뒤 화이트리스트 검증을 적용하십시오. 쉘 경유(system, sh -c) 실행은 금지합니다."
    languages = {"c", "cpp", "java"}
    patterns = [
        (r"Runtime\.getRuntime\(\)\.exec\s*\(", "Java Runtime.exec"),
        (r"new\s+ProcessBuilder\s*\(", "Java ProcessBuilder"),
        (r"\bsystem\s*\(", "C system()"),
        (r"\bpopen\s*\(", "C popen()"),
        (r"\bexec(l|le|lp|v|ve|vp|vpe)\s*\(", "C exec 계열"),
    ]


class LdapXpathInjectionRule(Rule):
    id = "SSC-A03-003"
    name = "LDAP/XPath Injection"
    severity = "MEDIUM"
    cwe = "CWE-90"
    description = "LDAP 검색 필터 또는 XPath 식이 문자열 연결로 조립됩니다."
    recommendation = "입력값을 이스케이프하고, 파라미터화된 검색 API 또는 변수 바인딩(XPathVariableResolver)을 사용하십시오."
    languages = {"java"}
    patterns = [
        (r"\.search\s*\([^)]*\+", "LDAP 검색 필터 연결"),
        (r"(compile|evaluate)\s*\(\s*\"[^\"]*\"\s*\+", "XPath 식 연결"),
    ]
