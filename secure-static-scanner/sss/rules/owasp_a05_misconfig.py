"""A05 Security Misconfiguration."""

from sss.models import Rule


class DebugModeRule(Rule):
    id = "SSC-A05-001"
    name = "디버그 모드/스택트레이스 노출"
    severity = "MEDIUM"
    cwe = "CWE-489"
    description = "디버그 설정 또는 스택트레이스 출력이 운영 코드에 남아 내부 구조가 노출될 수 있습니다."
    recommendation = "예외는 로깅 프레임워크로 기록하고 사용자에게는 일반화된 오류 메시지만 반환하십시오. 디버그 플래그는 배포 프로파일에서 비활성화하십시오."
    languages = {"c", "cpp", "java"}
    patterns = [
        (r"\.printStackTrace\s*\(\s*\)", "스택트레이스 직접 출력"),
        (r"(?i)\bdebug\s*=\s*true\b", "디버그 플래그 활성화"),
        (r"setProperty\s*\(\s*\"[^\"]*debug", "디버그 프로퍼티 설정"),
    ]


class DefaultPasswordRule(Rule):
    id = "SSC-A05-002"
    name = "기본/테스트 비밀번호 사용"
    severity = "HIGH"
    cwe = "CWE-1392"
    description = "admin/1234 등 잘 알려진 기본 비밀번호가 코드에 존재합니다."
    recommendation = "기본 계정을 제거하고, 초기 비밀번호는 배포 시 강제 변경되도록 하십시오."
    languages = None  # 모든 파일
    patterns = [
        r"(?i)\b(password|passwd|pwd)\s*=?\s*[\"'](admin|root|password|passw0rd|1234|12345678?|test|qwerty)[\"']",
    ]
