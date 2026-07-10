"""A07 Identification and Authentication Failures."""

from sss.models import Rule


class InsecurePasswordCompareRule(Rule):
    id = "SSC-A07-001"
    name = "안전하지 않은 비밀번호 비교"
    severity = "MEDIUM"
    cwe = "CWE-697"
    description = "== 비교(참조 비교) 또는 타이밍 공격에 취약한 문자열 비교로 비밀번호를 검사합니다."
    recommendation = "Java 는 MessageDigest.isEqual 등 상수 시간 비교를, 해시된 비밀번호는 PasswordEncoder.matches 를 사용하십시오."
    languages = {"c", "cpp", "java"}
    patterns = [
        (r"(?i)\bpassword\s*==\s*[\"a-z_]", "== 참조/값 비교"),
        (r"(?i)\.equals\s*\(\s*[\w.]*password", "타이밍 공격 가능 비교"),
        (r"(?i)\bstrcmp\s*\([^)]*password", "C strcmp 비교"),
    ]


class InsecureCookieRule(Rule):
    id = "SSC-A07-002"
    name = "쿠키 보안 옵션 미흡"
    severity = "MEDIUM"
    cwe = "CWE-614"
    description = "Secure/HttpOnly 옵션이 꺼져 있거나 확인이 필요합니다. 세션 쿠키가 평문 채널·스크립트에 노출될 수 있습니다."
    recommendation = "setSecure(true), setHttpOnly(true) 를 설정하고 SameSite 속성도 함께 지정하십시오."
    languages = {"java"}
    patterns = [
        (r"setSecure\s*\(\s*false\s*\)", "Secure 옵션 명시적 비활성화"),
        (r"setHttpOnly\s*\(\s*false\s*\)", "HttpOnly 옵션 명시적 비활성화"),
        (r"new\s+Cookie\s*\(", "쿠키 생성 — Secure/HttpOnly 설정 여부 확인 필요"),
    ]


class JwtValidationRule(Rule):
    id = "SSC-A07-003"
    name = "JWT 서명 검증 누락"
    severity = "HIGH"
    cwe = "CWE-347"
    description = "서명을 검증하지 않고 JWT 를 파싱하거나 none 알고리즘을 허용합니다."
    recommendation = "parseClaimsJws 등 서명 검증 API 만 사용하고, 허용 알고리즘을 서버에서 고정하십시오."
    languages = {"java"}
    patterns = [
        (r"parseClaimsJwt\s*\(", "서명 미검증 파싱(Jwt ≠ Jws)"),
        (r"(?i)algorithm\.none|\"none\"\s*.{0,20}algorithm", "none 알고리즘"),
        (r"JWT\.decode\s*\(", "검증 없는 decode (verify 필요)"),
    ]
