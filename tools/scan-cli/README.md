# scancli

상용 스캔 도구가 제공하는 **단일 엔드포인트 POST API**를 감싸서, 스캔을 실행하고 결과를 분석하는 CLI입니다.

```json
{
  "group": "scans",
  "action": "create",
  "data": { "username": "fossid", "key": "example", "scan_code": "scan_code" }
}
```

이 API의 특징은 세 가지이고, CLI 구조도 여기에 맞춰져 있습니다.

| API 특징 | CLI가 하는 일 |
| --- | --- |
| 엔드포인트가 하나, `action`만 바뀜 | 봉투(`group`/`action`)는 CLI가 조립. 사용자는 액션별 서브커맨드만 씀 |
| 인증(`username`/`key`)이 헤더가 아니라 **`data` 안**에 있음 | 전송 직전에 자동 병합. 출력에서는 `key`를 `***`로 마스킹 |
| `scan_code`가 모든 요청의 축 | 인자/환경변수/파일/stdin 어디로든 주입 가능 |

Python 3.8+ 표준 라이브러리만 사용합니다. `pip install` 없이 파일 하나만 있으면 실행됩니다.

## 빠른 시작

```bash
export SCAN_API_URL=https://fossid.example.com/api.php
export SCAN_API_USERNAME=fossid
export SCAN_API_KEY=xxxxxxxx          # 또는 --key-file

# 어떤 본문이 나가는지 먼저 확인 (전송 안 함, key 는 마스킹됨)
./scancli.py scan create --scan-code my-scan-001 --dry-run

# 생성 → 실행 → 완료 대기 → 결과 분석을 한 번에
./scancli.py scan run --scan-code my-scan-001
```

## 실제로 나가는 요청

```
$ ./scancli.py scan create --scan-code my-scan-001 --set scan_name="my project" --dry-run
[dry-run] POST https://fossid.example.com/api.php
{
  "group": "scans",
  "action": "create",
  "data": {
    "username": "fossid",
    "key": "***",
    "scan_name": "my project",
    "scan_code": "my-scan-001"
  }
}
```

`username`/`key`는 CLI가 넣습니다. 사용자는 `--scan-code`와 액션별 추가 필드(`--set`)만 신경 쓰면 됩니다.

## scan_code 주입 — 다른 시스템에서 받아오는 경우

`scan_code`는 4가지 경로로 받습니다. 우선순위는 **플래그 > 환경변수**입니다.

```bash
./scancli.py scan run --scan-code my-scan-001          # 값 직접
./scancli.py scan run --scan-code @code.txt            # 파일에서
echo my-scan-001 | ./scancli.py scan run --scan-code - # stdin (파이프)
SCAN_CODE=my-scan-001 ./scancli.py scan run            # 환경변수
```

앞뒤 공백/개행은 잘라내므로 `echo`, 파일 끝 개행, CI 변수 어느 쪽이든 그대로 물려도 됩니다.
`data` 안에 담기는 필드명이 `scan_code`가 아니면 `--scan-code-field code`로 바꿉니다.

## 명령

| 명령 | 보내는 action | 설명 |
| --- | --- | --- |
| `scan create` | `create` | 스캔 생성 |
| `scan start` | `run` | 스캔 실행 |
| `scan status` | `check_status` | 진행 상태/퍼센트 출력 |
| `scan report` | `get_results` | 결과를 표/JSON/CSV로 분석 출력 |
| `scan run` | `create` → `run` → `check_status`(폴링) → `get_results` | 전체 라이프사이클 (CI용) |
| `scan call <ACTION>` | `<ACTION>` | 문서에 있는 **임의의 scans 액션** 호출 |

액션 이름은 API 문서에 맞춰 바꿀 수 있습니다 — 각 명령의 `--action` 플래그나 `SCAN_ACTION_*` 환경변수를 쓰면 됩니다.
문서에만 있고 서브커맨드가 없는 액션은 `scan call`로 바로 부릅니다.

```bash
./scancli.py scan call get_identified_licenses --scan-code my-scan-001
./scancli.py scan call get_pending_files --scan-code my-scan-001 --format json
```

## 전체 라이프사이클

```
$ echo my-scan-001 | ./scancli.py scan run --scan-code - --interval 10
스캔 생성됨: my-scan-001
스캔 시작됨: my-scan-001
상태: running (37%) ... 10s 후 재확인
상태: finished
MATCH_TYPE  COMPONENT  VERSION  LICENSE_IDENTIFIER  PATH
----------  ---------  -------  ------------------  ---------------------
file        zlib       1.2.11   Zlib                /src/zlib/inflate.c
partial     openssl    1.1.1k   Apache-2.0          /src/ssl/handshake.c
file        readline   8.1      GPL-3.0-or-later    /vendor/readline/rl.c
file        curl       7.79.1   curl                /vendor/curl/easy.c
partial     lodash     4.17.20  MIT                 /lib/lodash.js

총 5건
```

이미 만들어진 스캔이면 `--skip-create`로 생성을 건너뜁니다.
상태 조회에 `type` 파라미터가 필요하면 `--status-type SCAN`을 줍니다.

## 결과 분석

결과 배열뿐 아니라 `{"1": {...}, "2": {...}}` 같은 **id → 객체 맵** 형태도 행으로 펼칩니다.
표 컬럼은 자동으로 고르고, 필요하면 지정합니다.

```bash
# 라이선스별 건수 집계
./scancli.py scan report --scan-code my-scan-001 --group-by license_identifier

# 컴포넌트별 집계
./scancli.py scan report --scan-code my-scan-001 --group-by component

# 컬럼 직접 지정
./scancli.py scan report --scan-code my-scan-001 --columns component,version,license_identifier

# 다른 도구로 넘기기
./scancli.py scan report --scan-code my-scan-001 --format csv  > result.csv
./scancli.py scan report --scan-code my-scan-001 --format json > result.json
```

```
$ ./scancli.py scan report --scan-code my-scan-001 --group-by license_identifier
LICENSE_IDENTIFIER  COUNT
------------------  -----
Apache-2.0          1
GPL-3.0-or-later    1
MIT                 1
Zlib                1
curl                1
------------------  -----
TOTAL               5
```

결과에 `severity`/`risk`/`cvss` 같은 필드가 있으면 심각도별 요약(`critical=1 high=2 ...`)도 함께 나옵니다.
없으면 건수만 표시합니다.

## CI 게이트 (종료 코드)

| 코드 | 의미 |
| --- | --- |
| 0 | 성공 |
| 1 | 오류 (네트워크, API 오류, 스캔 실패, 대기 타임아웃, 자격증명/scan_code 누락) |
| 2 | 인자 오류 |
| 3 | `--fail-on` / `--fail-if-over` 기준 초과 |

```bash
./scancli.py scan run --scan-code $SCAN_CODE --fail-if-over 0     # 결과가 하나라도 있으면 실패
./scancli.py scan report --scan-code $SCAN_CODE --fail-on high    # severity 필드가 있을 때
```

Jenkins 예시:

```groovy
stage('FossID Scan') {
  steps {
    withCredentials([string(credentialsId: 'fossid-api-key', variable: 'SCAN_API_KEY')]) {
      sh '''
        export SCAN_API_URL=https://fossid.example.com/api.php
        export SCAN_API_USERNAME=fossid
        python3 tools/scan-cli/scancli.py scan run \
          --scan-code "$SCAN_CODE" \
          --format json > scan-result.json
      '''
    }
  }
  post { always { archiveArtifacts artifacts: 'scan-result.json' } }
}
```

## 설정

우선순위: **CLI 플래그 > 환경변수 > 설정 파일 > 기본값**

| 환경변수 | 플래그 | 기본값 | 설명 |
| --- | --- | --- | --- |
| `SCAN_API_URL` | `--url` | (필수) | POST 엔드포인트 |
| `SCAN_API_USERNAME` | `--username` | (필수) | `data.username` |
| `SCAN_API_KEY` | `--key`, `--key-file` | (필수) | `data.key` |
| `SCAN_CODE` | `--scan-code` | | `data.scan_code` |
| `SCAN_API_CA_BUNDLE` | | | 사내 사설 인증서용 CA 번들 경로 |
| `SCAN_API_TIMEOUT` | `--timeout` | `60` | HTTP 타임아웃(초) |
| `SCAN_API_RETRIES` | `--retries` | `3` | 429/5xx/네트워크 오류 재시도 횟수 |
| `SCAN_ACTION_CREATE` | `--action` | `create` | 생성 액션 이름 |
| `SCAN_ACTION_START` | `--action` | `run` | 실행 액션 이름 |
| `SCAN_ACTION_STATUS` | `--action` | `check_status` | 상태 조회 액션 이름 |
| `SCAN_ACTION_RESULTS` | `--action` | `get_results` | 결과 조회 액션 이름 |

설정 파일은 `./scancli.json` 또는 `~/.config/scancli/config.json`을 자동으로 읽습니다.
`scancli.example.json`을 복사해서 쓰세요.

### key 취급

- `--key`로 넘기면 `ps`에서 argv가 보입니다. **`SCAN_API_KEY` 환경변수나 `--key-file`을 쓰세요.**
- `--dry-run`/`--verbose` 출력에서 `key`, `token`, `password`, `secret` 류 필드는 `***`로 가려집니다.
- 토큰이 든 `scancli.json`은 커밋하지 마세요 (`.gitignore`에 등록되어 있습니다).

## API 스펙이 확정되면 고칠 곳

응답 스키마를 확정하기 전까지는 흔한 키 이름을 순서대로 탐색합니다.
문서를 받으면 `scancli.py` 상단 상수만 실제 필드명으로 좁히면 되고, 명령 계층은 건드릴 필요가 없습니다.

| 상수 | 역할 |
| --- | --- |
| `CRED_USERNAME_FIELD` / `CRED_KEY_FIELD` | `data` 안 자격증명 필드명 |
| `UNWRAP_KEYS` | `{"data": {...}}`처럼 감싼 응답을 벗길 키 |
| `STATUS_KEYS` / `FINISHED_KEYS` / `PROGRESS_KEYS` | 상태·완료·진행률 필드 후보 |
| `FINDINGS_KEYS` | 결과 컬렉션 필드 후보 |
| `SEVERITY_KEYS` | 심각도 필드 후보 |
| `PREFERRED_COLUMNS` | 표에 우선 노출할 컬럼 순서 |
| `TERMINAL_OK` / `TERMINAL_FAIL` | 폴링 종료 상태값 |

응답의 최상위 `status`는 **성공 플래그**로 취급합니다(`"0"`이면 오류로 처리).
스캔 진행 상태는 `data` 안쪽의 `status`에서 읽습니다.

## 테스트

stub HTTP 서버를 띄워 실제로 요청/응답을 주고받습니다.

```bash
python3 tools/scan-cli/tests/test_scancli.py
```
