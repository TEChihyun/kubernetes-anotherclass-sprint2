"""A08 Software and Data Integrity Failures."""

from sss.models import Rule


class InsecureDeserializationRule(Rule):
    id = "SSC-A08-001"
    name = "안전하지 않은 역직렬화"
    severity = "HIGH"
    cwe = "CWE-502"
    description = "신뢰할 수 없는 데이터를 역직렬화하면 원격 코드 실행으로 이어질 수 있습니다."
    recommendation = "가능하면 JSON 등 데이터 전용 포맷을 사용하고, 불가피하면 ObjectInputFilter 로 허용 클래스를 제한하십시오."
    languages = {"java"}
    patterns = [
        (r"new\s+ObjectInputStream\s*\(", "네이티브 역직렬화 스트림"),
        (r"\.readObject\s*\(\s*\)", "readObject 호출"),
        (r"\.readUnshared\s*\(\s*\)", "readUnshared 호출"),
        (r"new\s+XMLDecoder\s*\(", "XMLDecoder 역직렬화"),
    ]


class DynamicCodeExecutionRule(Rule):
    id = "SSC-A08-002"
    name = "동적 코드 실행/리플렉션"
    severity = "MEDIUM"
    cwe = "CWE-470"
    description = "외부 입력이 클래스명·스크립트로 흘러들면 임의 코드가 실행될 수 있습니다."
    recommendation = "클래스명/스크립트를 외부 입력으로 받지 말고, 불가피하면 화이트리스트로 제한하십시오."
    languages = {"java"}
    patterns = [
        (r"Class\.forName\s*\(", "동적 클래스 로딩"),
        (r"\.newInstance\s*\(\s*\)", "리플렉션 인스턴스화"),
        (r"getMethod\s*\([^)]*\)\s*\.invoke", "리플렉션 메서드 호출"),
        (r"ScriptEngine\w*\s*\.\s*eval\s*\(|new\s+ScriptEngineManager", "스크립트 엔진 실행"),
        (r"System\.load(Library)?\s*\(", "네이티브 라이브러리 동적 로딩"),
    ]
