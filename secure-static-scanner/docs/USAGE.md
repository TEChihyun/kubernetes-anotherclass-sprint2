# Secure Static Scanner — 사용 가이드

## 1. 요구사항

- Python **3.10 이상** (3.11/3.12 권장)
- 외부 패키지 **불필요** — 표준 라이브러리만 사용하므로 폐쇄망에서도 동작합니다.

## 2. 기본 사용법

`secure-static-scanner` 디렉터리에서 실행하거나, `PYTHONPATH` 에 추가한 뒤 어디서든 실행합니다.

```bash
cd secure-static-scanner

# 디렉터리 전체 진단 (기본: 콘솔 출력)
python3 -m sss /path/to/project

# 단일 파일 진단
python3 -m sss /path/to/Login.java

# 색상 없이 출력 (CI 로그용)
python3 -m sss . --no-color
```

### 출력 예시

```
------------------------------------------------------------
SSC-A03-001  HIGH  SQL Injection
File           samples/Login.java
Line           26
Code           String query = "SELECT * FROM users WHERE name = '" + ...
CWE            CWE-89
Description    사용자 입력값이 SQL 문자열에 직접 연결되거나 ...
Recommendation PreparedStatement(또는 파라미터 바인딩)를 사용하고 ...
------------------------------------------------------------
총 파일 4 | Rule 31 | 취약점 38  [HIGH 18  MEDIUM 16  LOW 4]
```

## 3. 리포트 생성

`-f/--format` 을 여러 번 지정할 수 있습니다. 파일 리포트는 `-o` 디렉터리(기본 `sss-report/`)에 저장됩니다.

```bash
python3 -m sss src/ -f console -f markdown -f html -f json -o build/security
```

| 형식 | 파일 | 용도 |
|---|---|---|
| `console` | (표준출력) | 개발 중 즉시 확인 |
| `markdown` | `report.md` | PR 코멘트, 위키 첨부 |
| `html` | `report.html` | 대시보드 (심각도 파이차트, Rule별 바차트, 코드 보기 접기) |
| `json` | `report.json` | 후처리·타 시스템 연동 |

HTML 리포트는 단일 파일로 자체 완결(외부 리소스 없음)이며 라이트/다크 테마를 자동 반영합니다.

## 4. 주요 옵션

```
python3 -m sss [path] [옵션]

  -f, --format {console,json,markdown,html}   출력 형식 (반복 지정 가능)
  -o, --output-dir DIR      리포트 저장 위치 (기본: sss-report)
  --fail-on {high,medium,low,any,never}
                            이 심각도 이상 발견 시 종료코드 1 (기본: high)
  --exclude NAME            제외할 디렉터리 이름 (반복 지정 가능)
  --rule ID                 특정 Rule 만 실행 / '-ID' 로 제외 (반복 지정 가능)
  --no-color                콘솔 색상 비활성화
  --list-rules              로드된 Rule 목록 출력
  --version                 버전 출력
```

예시:

```bash
# Injection 계열만 검사
python3 -m sss src --rule SSC-A03-001 --rule SSC-A03-002

# 오탐이 많은 휴리스틱 Rule 제외
python3 -m sss src --rule -SSC-A01-002 --rule -SSC-TC-203

# 테스트 코드 디렉터리 제외, MEDIUM 이상이면 빌드 실패
python3 -m sss src --exclude test --exclude mock --fail-on medium
```

### 종료코드 (CI/CD 게이트)

| 코드 | 의미 |
|---|---|
| 0 | 통과 (임계값 이상 취약점 없음) |
| 1 | `--fail-on` 임계값 이상 취약점 발견 |
| 2 | 실행 오류 (경로 없음, Rule 로딩 실패 등) |

## 5. 오탐(False Positive) 억제

정적 패턴 매칭 특성상 오탐이 발생할 수 있습니다. 검토 후 문제없다고 판단한 라인에는
`sss:ignore` 주석을 붙이면 해당 라인의 모든 탐지가 제외됩니다.

```java
Runtime.getRuntime().exec(FIXED_COMMAND); // sss:ignore - 상수 명령만 실행
```

```c
int *p = (int *)aligned_buffer; /* sss:ignore */
```

억제보다 코드 수정이 우선입니다. 억제 주석에는 사유를 함께 남기는 것을 권장합니다.

## 6. Rule 추가 방법

`sss/rules/` 아래에 파이썬 파일을 하나 만들면 Scanner 가 **자동으로 로드**합니다.

### 6-1. 패턴 기반 Rule (가장 간단)

```python
# sss/rules/my_company_rules.py
from sss.models import Rule


class BannedApiRule(Rule):
    id = "SSC-CUSTOM-001"          # 고유 ID (중복 시 로딩 단계에서 오류)
    name = "사내 금지 API 사용"
    severity = "HIGH"              # HIGH | MEDIUM | LOW | INFO
    cwe = "CWE-676"
    description = "보안팀이 금지한 레거시 API 입니다."
    recommendation = "SecureApi.newCall() 로 교체하십시오."
    languages = {"java"}           # None 이면 모든 언어

    patterns = [
        r"LegacyApi\.call\s*\(",                       # 정규식만
        (r"OldCrypto\.encrypt\s*\(", "구형 암호화 모듈"),  # (정규식, 부가설명)
    ]
```

### 6-2. 문맥 분석이 필요한 Rule

여러 줄을 함께 봐야 하면 `detect()` 를 오버라이드합니다.
`source.scan_lines` 는 주석이 제거된 라인, `source.lines` 는 원본입니다.

```python
from sss.models import Finding, Rule, SourceFile


class MyContextRule(Rule):
    id = "SSC-CUSTOM-002"
    name = "..."
    severity = "MEDIUM"
    languages = {"java"}

    def detect(self, source: SourceFile) -> list[Finding]:
        findings = []
        for line_no, line in enumerate(source.scan_lines, start=1):
            if self._is_suspicious(line, source.scan_lines, line_no):
                finding = self.make_finding(source, line_no, "부가 설명")
                if finding:            # sss:ignore 라인이면 None 반환
                    findings.append(finding)
        return findings
```

작성 후 확인:

```bash
python3 -m sss --list-rules          # 새 Rule 이 목록에 보이는지
python3 -m unittest discover -s tests
```

## 7. CI/CD 연동

### GitHub Actions

```yaml
security-scan:
  runs-on: ubuntu-latest
  steps:
    - uses: actions/checkout@v4
    - name: Run Secure Static Scanner
      run: |
        cd secure-static-scanner
        python3 -m sss ${{ github.workspace }}/src \
          --no-color -f console -f html -f json -o "$GITHUB_WORKSPACE/sss-report" \
          --fail-on high
    - uses: actions/upload-artifact@v4
      if: always()
      with:
        name: sss-report
        path: sss-report/
```

### GitLab CI

```yaml
sss-scan:
  stage: test
  image: python:3.12-slim
  script:
    - cd secure-static-scanner
    - python3 -m sss "$CI_PROJECT_DIR/src" --no-color -f console -f html -o "$CI_PROJECT_DIR/sss-report" --fail-on high
  artifacts:
    when: always
    paths: [sss-report/]
```

### Jenkins (Declarative Pipeline)

```groovy
stage('Static Security Scan') {
    steps {
        sh 'cd secure-static-scanner && python3 -m sss ../src --no-color -f html -f json -o ../sss-report --fail-on high'
    }
    post {
        always { archiveArtifacts artifacts: 'sss-report/**' }
    }
}
```

### Git pre-commit hook (커밋 전 자동 검사)

`.git/hooks/pre-commit` (실행 권한 필요):

```bash
#!/bin/sh
python3 -m sss . --no-color --fail-on high || {
    echo "취약점(HIGH)이 발견되어 커밋을 차단합니다. 수정 후 다시 시도하세요."
    exit 1
}
```

## 8. 데모

의도적으로 취약하게 작성된 `samples/` 로 전체 기능을 확인할 수 있습니다.

```bash
python3 -m sss samples -f console -f html -o /tmp/sss-demo
# /tmp/sss-demo/report.html 을 브라우저로 열기
```
