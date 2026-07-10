"""A02 Cryptographic Failures."""

from sss.models import Rule


class WeakHashRule(Rule):
    id = "SSC-A02-001"
    name = "취약한 해시 알고리즘 사용"
    severity = "HIGH"
    cwe = "CWE-327"
    description = "MD5/SHA-1 은 충돌 공격이 가능하여 보안 용도로 사용할 수 없습니다."
    recommendation = "SHA-256 이상을 사용하고, 비밀번호 저장에는 bcrypt/scrypt/Argon2 를 사용하십시오."
    languages = {"c", "cpp", "java"}
    patterns = [
        (r"MessageDigest\.getInstance\(\s*\"(MD5|SHA-?1)\"", "Java MessageDigest"),
        (r"\bMD5(_Init|_Update|_Final)?\s*\(", "OpenSSL MD5 API"),
        (r"\bSHA1(_Init|_Update|_Final)?\s*\(", "OpenSSL SHA1 API"),
        (r"DigestUtils\.(md5|sha1)", "commons-codec"),
    ]


class WeakCipherRule(Rule):
    id = "SSC-A02-002"
    name = "취약한 암호 알고리즘/모드 사용"
    severity = "HIGH"
    cwe = "CWE-327"
    description = "DES 알고리즘과 ECB 모드는 패턴 노출·전수조사에 취약합니다."
    recommendation = "AES-256 과 GCM 등 인증된 운용 모드(AEAD)를 사용하십시오. 예: Cipher.getInstance(\"AES/GCM/NoPadding\")"
    languages = {"c", "cpp", "java"}
    patterns = [
        (r"Cipher\.getInstance\(\s*\"[^\"]*ECB", "ECB 모드"),
        (r"Cipher\.getInstance\(\s*\"(DES|DESede|RC4|Blowfish)", "취약 알고리즘"),
        (r"\bDESKeySpec\b", "DES 키 스펙"),
        (r"\bDES_(ecb|cbc|set_key)", "OpenSSL DES API"),
        (r"EVP_(des|rc4|bf)_", "OpenSSL 취약 cipher"),
    ]


class StaticIvRule(Rule):
    id = "SSC-A02-003"
    name = "고정(하드코딩) IV 사용"
    severity = "MEDIUM"
    cwe = "CWE-329"
    description = "IV(초기화 벡터)가 상수로 고정되어 있어 동일 평문이 동일 암호문으로 노출됩니다."
    recommendation = "SecureRandom 으로 매 암호화마다 새로운 IV 를 생성하고 암호문과 함께 저장하십시오."
    languages = {"java"}
    patterns = [
        r"new\s+IvParameterSpec\s*\(\s*\"",
        r"new\s+IvParameterSpec\s*\(\s*new\s+byte\[\]\s*\{",
    ]


class HardcodedSecretRule(Rule):
    id = "SSC-A02-004"
    name = "하드코딩된 비밀정보"
    severity = "HIGH"
    cwe = "CWE-798"
    description = "비밀번호/키/토큰이 소스코드에 하드코딩되어 있습니다. 저장소 접근 권한이 있는 누구나 확인할 수 있습니다."
    recommendation = "환경변수, Vault, Kubernetes Secret 등 외부 비밀 관리 수단으로 분리하십시오."
    languages = {"c", "cpp", "java"}
    patterns = [
        (
            r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|access[_-]?token)\b"
            r"\s*=\s*\"[^\"]{4,}\"",
            "비밀정보 리터럴 대입",
        ),
        (r"SecretKeySpec\s*\(\s*\"[^\"]+\"\s*\.getBytes", "하드코딩 암호화 키"),
    ]
