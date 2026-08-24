# scancli

`{"group": "scans", "action": ..., "data": {...}}` 형태의 **단일 엔드포인트 POST API**를 감싸서
스캔을 만들고 결과를 분석하는 CLI입니다.

- Python 3.8+ 표준 라이브러리만 사용 — `pip install` 불필요, 파일 하나만 있으면 실행됩니다.
- 엔드포인트 / 인증 / 액션 이름 / `data` 필드가 전부 **설정으로 분리**되어 있어, API 스펙이 확정되면 값만 채우면 됩니다.
- CI(Jenkins)에서 쓸 수 있도록 심각도 기준 종료 코드(`--fail-on`)를 지원합니다.

## 빠른 시작

```bash
export SCAN_API_URL=https://api.example.com/v1/rpc
export SCAN_API_TOKEN=xxxxxxxx

# 1) 어떤 본문이 나가는지 먼저 확인 (요청 전송 안 함)
./scancli.py scan create --set target=https://myapp.example.com --dry-run

# 2) 스캔 생성
./scancli.py scan create --set target=https://myapp.example.com

# 3) 상태 확인
./scancli.py scan status scan-9f2

# 4) 결과 분석 출력
./scancli.py scan report scan-9f2

# 5) 생성 → 완료 대기 → 리포트를 한 번에 (CI용)
./scancli.py scan run --set target=https://myapp.example.com --fail-on high
```

## 실제로 나가는 요청

`--set`/`--data` 로 넣은 값이 그대로 `data` 안에 들어갑니다.

```
$ ./scancli.py scan create --set target=https://myapp.example.com --set options.depth=3 --dry-run
[dry-run] POST https://api.example.com/v1/rpc
{
  "group": "scans",
  "action": "create",
  "data": {
    "target": "https://myapp.example.com",
    "options": {
      "depth": 3
    }
  }
}
```

## 출력 예시

```
$ ./scancli.py scan run --set target=https://myapp.example.com --fail-on high
스캔 생성됨: scan-9f2
상태: completed
SEVERITY  TITLE                                         TARGET
--------  --------------------------------------------  ---------------------------
CRITICAL  Kubernetes API server anonymous auth enabled  kube-apiserver
HIGH      Container runs as root                        api-tester-1231/deployment
HIGH      No resource limits                            anotherclass-222/deployment
MEDIUM    Secret mounted as env var                     anotherclass-222/secret
LOW       Image tag is mutable                          1.0.0
INFO      Readiness probe configured                    deployment

findings: 6  critical=1  high=2  medium=1  low=1  info=1
high 이상 3건 발견 — 실패 처리합니다.
$ echo $?
3
```

## 명령

| 명령 | 보내는 action | 설명 |
| --- | --- | --- |
| `scan create` | `create` | 스캔 생성. `--wait` 를 주면 완료까지 폴링 후 리포트 |
| `scan run` | `create` → `get` | 생성 + 대기 + 리포트 (CI용) |
| `scan status <id>` | `get` | 상태만 출력 |
| `scan report <id>` | `get` | 결과를 표/JSON/CSV로 분석 출력 |
| `scan list` | `list` | 스캔 목록 (원본 JSON 출력) |

## data 값 넣는 법

```bash
# key=value (중첩 키는 점 표기)
--set target=https://example.com --set options.depth=3 --set tags=prod,web

# JSON 문자열
--data '{"target":"https://example.com","options":{"depth":3}}'

# 파일
--data @payload.json

# stdin
cat payload.json | ./scancli.py scan create --data @-
```

`--data` 로 넣은 값 위에 `--set` 값이 덮어써집니다.

값 변환 규칙: `true`/`false`/`null` → 불리언/널, 숫자 → 숫자, `[...]`/`{...}` → JSON,
쉼표 포함 문자열 → 배열, 나머지는 문자열. URL은 문자열로 유지됩니다.

## 설정

우선순위: **CLI 플래그 > 환경변수 > 설정 파일 > 기본값**

| 환경변수 | 플래그 | 기본값 | 설명 |
| --- | --- | --- | --- |
| `SCAN_API_URL` | `--url` | (필수) | POST 엔드포인트 |
| `SCAN_API_TOKEN` | `--token` | | 인증 토큰 |
| `SCAN_API_AUTH_HEADER` | | `Authorization` | 토큰을 실을 헤더명 |
| `SCAN_API_AUTH_SCHEME` | | `Bearer` | 토큰 앞에 붙는 스킴. 빈 값이면 토큰만 전송 |
| `SCAN_API_CA_BUNDLE` | | | 사설 인증서용 CA 번들 경로 |
| `SCAN_API_TIMEOUT` | `--timeout` | `30` | HTTP 타임아웃(초) |
| `SCAN_API_RETRIES` | `--retries` | `3` | 429/5xx/네트워크 오류 재시도 횟수 |
| `SCAN_ACTION_CREATE` | | `create` | 생성 액션 이름 |
| `SCAN_ACTION_GET` | | `get` | 조회 액션 이름 |
| `SCAN_ACTION_LIST` | | `list` | 목록 액션 이름 |

설정 파일은 `./scancli.json` 또는 `~/.config/scancli/config.json` 을 자동으로 읽고,
`--config` 로 경로를 직접 지정할 수도 있습니다. `scancli.example.json` 을 복사해서 쓰세요.

> 토큰이 든 `scancli.json` 은 커밋하지 마세요 (`.gitignore` 에 등록되어 있습니다).

인증 방식이 `Authorization: Bearer` 가 아니면:

```bash
# X-API-Key: xxxx
SCAN_API_AUTH_HEADER=X-API-Key SCAN_API_AUTH_SCHEME= ./scancli.py scan list

# 임의의 헤더 추가
./scancli.py scan list --header X-Team devops
```

## 종료 코드

| 코드 | 의미 |
| --- | --- |
| 0 | 성공 |
| 1 | 오류 (네트워크, API 오류, 스캔 실패, 대기 타임아웃) |
| 2 | 인자 오류 |
| 3 | `--fail-on` 기준 이상의 findings 발견 |

## Jenkins 파이프라인 예시

```groovy
stage('Security Scan') {
  steps {
    withCredentials([string(credentialsId: 'scan-api-token', variable: 'SCAN_API_TOKEN')]) {
      sh '''
        export SCAN_API_URL=https://api.example.com/v1/rpc
        python3 tools/scan-cli/scancli.py scan run \
          --set target=https://myapp.example.com \
          --set ref=$GIT_COMMIT \
          --format json --fail-on high > scan-report.json
      '''
    }
  }
  post { always { archiveArtifacts artifacts: 'scan-report.json' } }
}
```

`--fail-on high` 일 때 high 이상이 나오면 종료 코드 3으로 빌드가 실패합니다.

## API 스펙이 확정되면 고칠 곳

응답 스키마를 아직 모르기 때문에, 지금은 흔히 쓰이는 키 이름을 순서대로 탐색합니다.
스펙을 받으면 `scancli.py` 상단의 상수만 실제 필드명으로 좁히면 됩니다.

| 상수 | 역할 |
| --- | --- |
| `ID_KEYS` | 응답에서 스캔 ID를 찾을 키 후보 |
| `STATUS_KEYS` | 상태 필드 후보 |
| `FINDINGS_KEYS` | 결과 배열 필드 후보 |
| `SEVERITY_KEYS` / `TITLE_KEYS` / `TARGET_KEYS` / `DESCRIPTION_KEYS` | 개별 finding 필드 후보 |
| `UNWRAP_KEYS` | `{"data": {...}}` 처럼 한 겹 감싼 응답을 벗길 키 |
| `TERMINAL_OK` / `TERMINAL_FAIL` | 폴링 종료 상태값 |

조회 시 ID를 담는 필드명이 `id` 가 아니면 `--id-field scan_id` 로 바꿉니다.

## 테스트

stub HTTP 서버를 띄워 실제로 요청/응답을 주고받는 테스트입니다.

```bash
python3 tools/scan-cli/tests/test_scancli.py
```
