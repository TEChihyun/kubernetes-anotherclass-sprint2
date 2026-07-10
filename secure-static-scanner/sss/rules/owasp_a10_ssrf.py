"""A10 Server-Side Request Forgery."""

from sss.models import Rule


class SsrfRule(Rule):
    id = "SSC-A10-001"
    name = "SSRF 의심 — 가변 URL 서버측 요청"
    severity = "MEDIUM"
    cwe = "CWE-918"
    description = "변수(외부 입력 가능성)로 만든 URL 로 서버가 직접 요청을 보냅니다. 내부망 자원 접근에 악용될 수 있습니다."
    recommendation = "요청 가능한 호스트를 화이트리스트로 제한하고, 사용자 입력 URL 은 스킴/호스트/포트를 검증하십시오. 리다이렉트 추적도 제한해야 합니다."
    languages = {"c", "cpp", "java"}
    patterns = [
        # new URL( 뒤 첫 인자가 문자열 리터럴이 아닌 경우
        (r"new\s+URL\s*\(\s*[^\")\s]", "가변 URL 생성"),
        (r"\.openConnection\s*\(\s*\)", "URLConnection 직접 연결"),
        (
            r"restTemplate\.(getForObject|getForEntity|postForObject|exchange)\s*\(\s*[^\")\s]",
            "RestTemplate 가변 URL 호출",
        ),
        (r"HttpClient\.newHttpClient|HttpRequest\.newBuilder\s*\(\s*[^\")\s]", "HttpClient 가변 요청"),
        (r"curl_easy_setopt\s*\([^,]+,\s*CURLOPT_URL\s*,\s*[^\")\s]", "libcurl 가변 URL"),
    ]
