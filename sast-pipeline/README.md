# AESA Build & SAST Pipeline

`23.45.124.158:8000` Git 서버의 소스를 받아 빌드하고, csbuild 로 SAST 분석까지 수행한 뒤
워크스페이스를 정리하는 Jenkins 파이프라인.

인프라는 두 호스트로 나뉘어 있습니다.

| 역할 | 주소 | 사용처 |
|------|------|--------|
| Git 서버 | `23.45.124.158:8000` | 분석 대상 소스 체크아웃 |
| Docker 레지스트리 | `192.168.56.105:5000` | `aesa-build`, `static:4.9` 이미지 pull |

```
sast-pipeline/
├── Jenkinsfile                # 파이프라인 본체
└── docker/
    └── Dockerfile.sast        # 빌드 툴체인 + SAST 통합 이미지
```

## 파이프라인 흐름

| Stage | 내용 |
|-------|------|
| 준비 | UID/GID 계산, 레지스트리 로그인, 베이스 이미지 pull (retry 3) |
| 소스 체크아웃 | `src/` 하위로 shallow clone, 커밋 SHA 기록 |
| 소스 빌드 | `aesa-build:1.0.0` 컨테이너에서 `make build -j$(nproc)` |
| SAST 이미지 빌드 | `Dockerfile.sast` 로 `aesa-sast:4.9-1.0.0` 생성 + 툴체인 검증 |
| SAST 분석 | `git clean -xffd` 후 `csbuild make --` |
| 분석 결과 검증 | 캡처 0건 여부 확인 |
| post.always | `out/` 아카이빙 (정리보다 **먼저**) |
| post.cleanup | 컨테이너 회수 → 소유권 복구 → `cleanWs` |

## 적용 전 반드시 확인할 3가지

### 1. `Dockerfile.sast` 의 `SAST_HOME`

`/opt/static` 은 추정값입니다. 실제 경로를 확인하세요.

```bash
docker run --rm 192.168.56.105:5000/static:4.9 sh -lc 'command -v csbuild; ls -d /opt/*'
```

경로가 다르면 `Dockerfile.sast` 의 `ARG SAST_HOME` 한 줄만 고치면 됩니다.
`csbuild` 가 여러 디렉토리에 흩어져 있으면 `COPY --from` 을 그만큼 늘리세요.
`Dockerfile.sast` 마지막 `RUN command -v csbuild && command -v make` 가
이 설정이 틀렸을 때 이미지 빌드 시점에 바로 실패시킵니다.

### 2. 레지스트리 포트

이미지 저장소는 Git 서버와 다른 호스트(`192.168.56.105`)에 있습니다.
포트는 `5000`(docker distribution 기본값)으로 가정했습니다.
Harbor / Nexus 등을 쓰고 있다면 포트가 다르므로 먼저 확인하세요.

```bash
# 어느 포트가 열려 있는지
curl -s -o /dev/null -w '%{http_code}\n' http://192.168.56.105:5000/v2/

# 저장된 이미지 목록 (레지스트리 API v2)
curl -s http://192.168.56.105:5000/v2/_catalog
```

값이 다르면 `Jenkinsfile` 의 `REGISTRY` 한 줄만 교체하면 됩니다
(`BUILD_IMAGE` / `STATIC_IMAGE` 가 이 값을 참조합니다).

HTTP 레지스트리라면 **빌드 에이전트**에 아래 설정 후 docker 재시작이 필요합니다.
없으면 `http: server gave HTTP response to HTTPS client` 로 pull 이 실패합니다.

```json
// /etc/docker/daemon.json
{ "insecure-registries": ["192.168.56.105:5000"] }
```

인증이 없는 레지스트리면 `REGISTRY_CREDENTIALS_ID` 를 `''` 로 두세요.

> 두 호스트가 서로 다른 대역(`23.45.x` / `192.168.56.x`)입니다.
> 빌드 에이전트에서 **양쪽 모두** 도달 가능한지 먼저 확인하세요.

### 3. Jenkins Credentials 와 잡 구성

| ID | 종류 | 용도 |
|----|------|------|
| `git-server-cred` | Username with password | Git 서버 |
| `docker-registry-cred` | Username with password | 사설 레지스트리 |

에이전트에는 `build-center` 라벨과 docker CLI 접근 권한이 필요합니다.

**잡은 반드시 "Pipeline script from SCM" 으로 만드세요.**
`Dockerfile.sast` 를 워크스페이스로 가져오기 위해 Jenkins 의 기본 체크아웃에
의존합니다. 스크립트를 웹 UI 에 직접 붙여넣는 "Pipeline script" 방식으로는
Dockerfile 이 워크스페이스에 없어 'SAST 이미지 빌드' stage 가 실패합니다.

- Script Path: `sast-pipeline/Jenkinsfile`
- 이 디렉토리를 다른 경로로 옮기면 `Jenkinsfile` 의 `PIPELINE_DIR` 도 함께 수정

## 파라미터

| 이름 | 기본값 | 설명 |
|------|--------|------|
| `GIT_REPO_PATH` | `CDE-OOOOO` | 그룹이 있으면 `group/CDE-OOOOO` |
| `SRC_BRANCH` | `main` | 분석 대상 브랜치 |
| `RUN_SAST` | `true` | 해제 시 빌드까지만 (커밋 단위 빠른 검증) |
| `KEEP_WORKSPACE` | `false` | 체크 시 워크스페이스 보존 (실패 분석용) |

## 설계상 주의점

**정리는 stage 가 아니라 `post.cleanup` 에 있습니다.**
stage 로 두면 빌드나 SAST 가 실패했을 때 정리가 실행되지 않고, 실패한 잡일수록
산출물이 크기 때문에 빌드센터 디스크는 "실패할 때만" 차오릅니다.
`post.cleanup` 은 성공·실패·중단·타임아웃 전부에서 실행되므로
각 stage 마다 `cleanWs` 를 중복으로 넣을 필요가 없습니다.

**컨테이너를 `-u $(id -u):$(id -g)` 로 실행합니다.**
root 로 실행하면 산출물이 root 소유가 되어 마지막 `cleanWs` 가 Permission denied 로
실패합니다. 그래도 남는 경우를 대비해 `post.cleanup` 에 chown 안전망이 있습니다.

**SAST 직전에 `git clean -xffd` 로 소스를 완전히 초기화합니다.**
빌드 캡처형 SAST 의 가장 흔한 실패입니다. 이전 빌드 산출물이 남아 있으면
make 가 "할 일 없음" 으로 끝나고 csbuild 는 아무것도 캡처하지 못한 채 성공합니다.
`make clean` 은 타겟이 없을 수 있어 `git clean` 을 씁니다.
'분석 결과 검증' stage 가 캡처 0건을 잡아내는 방어선입니다.

**이미지 이름은 소문자입니다.**
Docker repository 이름은 대문자를 허용하지 않습니다.
`AESA_build` 는 `invalid reference format: repository name must be lowercase` 로
실패하므로 `aesa-build` 로 표기했습니다.

## 남은 과제

현재 파이프라인은 분석을 수행하고 로그/리포트를 보존하는 데까지입니다.
운영에 올리려면 다음이 추가로 필요합니다.

- **품질 게이트** — 결함 등급별 임계치로 빌드를 `unstable`/`failure` 처리.
  csbuild 리포트의 출력 포맷을 확인한 뒤 '분석 결과 검증' stage 에 조건을 추가하세요.
- **리포트 시각화** — Warnings NG 플러그인의 `recordIssues` 연동.
- **트리거 분리** — 캡처 빌드는 일반 빌드보다 느립니다.
  커밋 훅은 `RUN_SAST=false`, 야간 cron 은 `RUN_SAST=true` 로 나누는 것을 권장.
- **라이선스 동시성 제어** — 상용 도구가 동시 실행 수를 제한하면
  Lockable Resources 플러그인으로 SAST stage 를 직렬화.
