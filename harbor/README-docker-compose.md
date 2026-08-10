# Ubuntu 24.04 + Docker Compose 로 Harbor 구축하기

Harbor 는 **docker compose 설치가 공식 표준 방식**입니다. `goharbor/harbor` 릴리즈에 들어 있는 installer(`install.sh`)가 `docker-compose.yml` 을 생성해서 컨테이너를 띄우는 구조예요.
쿠버네티스에 올리는 방법은 [README.md](./README.md) 를 참고하세요.

> 기준일: 2026-08 / Harbor **v2.15.2**

## 어떤 방식을 고를까

| | docker compose (이 문서) | Kubernetes + Helm ([README.md](./README.md)) |
|---|---|---|
| 설치 난이도 | 쉬움 (30분) | 어려움 (클러스터부터 구축) |
| 공식 지원 | 표준 설치 방식 | 공식 Helm 차트 |
| 고가용성 | 불가 (단일 호스트) | 가능 (replica 확장) |
| 자원 사용 | 적음 | 많음 |
| 업그레이드 | 수동(내려받기 → migrate → 재기동) | `helm upgrade` |
| 적합한 경우 | 실습, 소규모 팀, **레지스트리 전용 서버** | 운영, 클러스터에 이미 다 얹는 경우 |

> 실무에서는 **레지스트리를 쓰는 클러스터와 분리된 별도 호스트에 compose 로 두는 구성**이 흔합니다. 클러스터를 재구축해도 이미지가 날아가지 않기 때문입니다.

## 사양

| 구분 | 최소 | 권장 |
|---|---|---|
| vCPU | 2 | 4 |
| RAM | 4 GB | 8 GB |
| Disk | 40 GB | 160 GB 이상 (이미지 저장 공간) |

이 문서는 호스트 IP `192.168.0.40`, 도메인 `harbor.local` 을 가정합니다.

```bash
export NODE_IP=192.168.0.40
export HARBOR_DOMAIN=harbor.local
```

---

## 1. Docker Engine + Compose plugin 설치

Harbor installer 는 Docker 20.10 이상, Docker Compose plugin(`docker compose`)을 요구합니다.

> **Compose 버전 표기 주의**: Docker Compose 는 v2 다음에 **v5 로 건너뛰었습니다.** 레거시 *compose 파일 포맷* 버전(`version: "2"`, `version: "3"`)과 혼동되는 것을 피하려고 3·4 를 건너뛴 것이라, `v5.3.1` 같은 버전이 나와도 정상입니다.
> 독립 실행형 v1 바이너리(`docker-compose`)는 2025년 4월에 완전히 제거되었으므로, 반드시 plugin 방식(`docker compose`, 하이픈 없음)을 쓰세요.

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg openssl

# Docker 공식 apt 저장소
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | \
  sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu noble stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io \
                        docker-buildx-plugin docker-compose-plugin

sudo systemctl enable --now docker
sudo usermod -aG docker $USER && newgrp docker

# 확인
docker version
docker compose version      # v2.x 이상. 현재는 v5.x 가 나옵니다 (v3/v4 는 건너뛴 버전)
```

`/etc/hosts` 에 도메인을 등록합니다.

```bash
echo "${NODE_IP} ${HARBOR_DOMAIN}" | sudo tee -a /etc/hosts
```

방화벽을 쓴다면 80/443 을 엽니다.

```bash
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
```

---

## 2. TLS 인증서 생성

쿠버네티스 편과 동일하게 자체서명 CA 를 만듭니다. (공인 도메인이 있으면 Let's Encrypt 인증서를 쓰고 이 단계를 건너뛰세요)

```bash
sudo mkdir -p /data/cert && cd /data/cert

# 2-1. CA
sudo openssl genrsa -out ca.key 4096
sudo openssl req -x509 -new -nodes -sha512 -days 3650 \
  -key ca.key -out ca.crt \
  -subj "/C=KR/ST=Seoul/L=Seoul/O=anotherclass/OU=devops/CN=harbor-ca"

# 2-2. 서버 키 / CSR
sudo openssl genrsa -out harbor.key 4096
sudo openssl req -sha512 -new \
  -key harbor.key -out harbor.csr \
  -subj "/C=KR/ST=Seoul/L=Seoul/O=anotherclass/OU=devops/CN=${HARBOR_DOMAIN}"

# 2-3. SAN 확장
sudo tee v3.ext > /dev/null <<EOF
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage=digitalSignature,nonRepudiation,keyEncipherment,dataEncipherment
extendedKeyUsage=serverAuth
subjectAltName=@alt_names

[alt_names]
DNS.1=${HARBOR_DOMAIN}
IP.1=${NODE_IP}
EOF

# 2-4. 서버 인증서 발급
sudo openssl x509 -req -sha512 -days 3650 \
  -extfile v3.ext \
  -CA ca.crt -CAkey ca.key -CAcreateserial \
  -in harbor.csr -out harbor.crt

# 확인
sudo openssl x509 -in harbor.crt -noout -text | grep -A1 "Subject Alternative Name"
```

---

## 3. Harbor installer 내려받기

**offline installer** 는 컨테이너 이미지까지 포함(약 800MB)해서 폐쇄망에서도 설치됩니다. 인터넷이 되는 환경이면 online 이 가볍습니다.

```bash
cd /opt
sudo curl -LO https://github.com/goharbor/harbor/releases/download/v2.15.2/harbor-offline-installer-v2.15.2.tgz
sudo tar xzvf harbor-offline-installer-v2.15.2.tgz
cd /opt/harbor
ls
# common.sh  harbor.v2.15.2.tar.gz  harbor.yml.tmpl  install.sh  prepare  LICENSE
```

online installer 를 쓰려면 파일명만 바꾸면 됩니다.

```bash
sudo curl -LO https://github.com/goharbor/harbor/releases/download/v2.15.2/harbor-online-installer-v2.15.2.tgz
```

---

## 4. harbor.yml 작성

`harbor.yml.tmpl` 을 복사해서 편집합니다.

```bash
cd /opt/harbor
sudo cp harbor.yml.tmpl harbor.yml
sudo vi harbor.yml
```

최소한 아래 4곳을 고칩니다.

```yaml
# 1) 접속 도메인 (localhost / 127.0.0.1 은 사용 불가)
hostname: harbor.local

http:
  port: 80

# 2) 인증서 경로
https:
  port: 443
  certificate: /data/cert/harbor.crt
  private_key: /data/cert/harbor.key

# 3) 최초 admin 비밀번호 (설치 후 UI 에서 변경)
harbor_admin_password: Harbor12345

database:
  password: root123          # 운영에서는 반드시 변경
  max_idle_conns: 100
  max_open_conns: 900

# 4) 데이터 저장 경로 (이미지 실데이터가 여기 쌓임)
data_volume: /data

trivy:
  ignore_unfixed: false
  skip_update: false
  offline_scan: false
  security_check: vuln

log:
  level: info
  local:
    rotate_count: 50
    rotate_size: 200M
    location: /var/log/harbor

_version: 2.15.0
```

주의할 점 몇 가지:

- `hostname` 은 **클라이언트가 접속할 이름**이어야 합니다. `localhost` 나 `127.0.0.1` 을 넣으면 installer 가 거부합니다.
- HTTPS 를 안 쓰려면 `https:` 블록 전체를 주석 처리하면 되지만, 그러면 모든 docker 클라이언트에 `insecure-registries` 설정이 필요해 권장하지 않습니다.
- 앞단에 별도 리버스 프록시(L7 LB 등)를 둔다면 `external_url` 을 설정하세요. 이 값이 있으면 `hostname` 은 무시됩니다.
- `data_volume` 은 디스크 여유가 큰 경로로 잡으세요. 별도 디스크를 마운트하는 걸 권장합니다.

---

## 5. 설치 실행

```bash
cd /opt/harbor
sudo ./install.sh --with-trivy
```

- `--with-trivy` : 이미지 취약점 스캐너 포함. 메모리 4GB 미만이면 빼세요.
- `--with-notary`, `--with-chartmuseum` 은 **제거된 옵션**입니다. 오래된 블로그를 보고 넣으면 설치가 실패합니다.

내부적으로 이런 순서로 진행됩니다.

```
docker / docker compose 설치 확인
→ harbor.v2.15.2.tar.gz 이미지 로드
→ ./prepare 실행 (harbor.yml → docker-compose.yml + common/config/* 생성)
→ docker compose up -d
```

마지막에 `----Harbor has been installed and started successfully.----` 가 나오면 성공입니다.

```bash
sudo docker compose -f /opt/harbor/docker-compose.yml ps
```

정상이면 아래 컨테이너들이 뜹니다.

```
NAME                STATUS
harbor-core         Up (healthy)
harbor-db           Up (healthy)
harbor-jobservice   Up (healthy)
harbor-log          Up (healthy)
harbor-portal       Up (healthy)
nginx               Up (healthy)
redis               Up (healthy)
registry            Up (healthy)
registryctl         Up (healthy)
trivy-adapter       Up (healthy)
```

---

## 6. 접속 확인

접속할 PC 의 hosts 파일에 도메인을 등록합니다.

- Windows: `C:\Windows\System32\drivers\etc\hosts`
- macOS/Linux: `/etc/hosts`

```
192.168.0.40  harbor.local
```

브라우저에서 `https://harbor.local` 접속 → `admin` / `Harbor12345` 로 로그인 → **비밀번호 변경**.

서버에서 CLI 로 확인:

```bash
curl -I --cacert /data/cert/ca.crt https://${HARBOR_DOMAIN}/api/v2.0/systeminfo
```

---

## 7. CA 신뢰 등록 후 push / pull

자체서명 인증서이므로 **이미지를 주고받을 모든 머신**에 CA 를 등록해야 합니다. 안 하면 `x509: certificate signed by unknown authority` 가 납니다.

```bash
# Docker 용 (디렉터리 이름 = 레지스트리 주소, 포트가 443 이 아니면 포트까지 포함)
sudo mkdir -p /etc/docker/certs.d/${HARBOR_DOMAIN}
sudo cp /data/cert/ca.crt /etc/docker/certs.d/${HARBOR_DOMAIN}/ca.crt

# OS 신뢰 저장소에도 등록 (containerd, curl, 각종 도구가 함께 신뢰)
sudo cp /data/cert/ca.crt /usr/local/share/ca-certificates/harbor-ca.crt
sudo update-ca-certificates
```

> `certs.d` 변경은 데몬 재시작 없이 반영됩니다. `systemctl restart docker` 는 Harbor 컨테이너까지 함께 내리므로 불필요하게 실행하지 마세요(10장 참고).

### 7-1. 로그인

```bash
docker login ${HARBOR_DOMAIN} -u admin
# Password: harbor.yml 의 harbor_admin_password 값
```

### 7-2. 프로젝트 먼저 만들기

**Harbor 는 Docker Hub 와 달리 push 할 때 프로젝트를 자동 생성하지 않습니다.** 없는 프로젝트로 push 하면 `unauthorized to access repository` 가 납니다.

웹 UI 에서 `Projects > NEW PROJECT` 로 만들거나, API 로 만듭니다.

```bash
curl -u admin:'<비밀번호>' --cacert /data/cert/ca.crt \
  -X POST -H "Content-Type: application/json" \
  https://${HARBOR_DOMAIN}/api/v2.0/projects \
  -d '{"project_name":"anotherclass","public":false}'

# 목록 확인
curl -s -u admin:'<비밀번호>' --cacert /data/cert/ca.crt \
  https://${HARBOR_DOMAIN}/api/v2.0/projects | jq '.[].name'
```

기본으로 제공되는 `library` 프로젝트를 그대로 써도 됩니다.

### 7-3. 이미지 이름 규칙

```
<Harbor주소>/<프로젝트>/<이미지이름>:<태그>
```

**프로젝트 계층이 반드시 하나 있어야 합니다.** `23.45.124.158/nginx:latest` 처럼 프로젝트를 빼면 push 가 실패합니다.

### 7-4. 태그 후 push

```bash
# 로컬 이미지 확인
docker images

# 태그 (원본 이미지는 그대로 두고 이름표만 하나 더 붙는 것)
docker tag nginx:1.27-alpine ${HARBOR_DOMAIN}/anotherclass/nginx:1.27-alpine

# push
docker push ${HARBOR_DOMAIN}/anotherclass/nginx:1.27-alpine
```

### 7-5. 확인

웹 UI 의 프로젝트 > Repositories 에서 확인하거나 API 로 조회합니다.

```bash
# 저장소 목록
curl -s -u admin:'<비밀번호>' --cacert /data/cert/ca.crt \
  "https://${HARBOR_DOMAIN}/api/v2.0/projects/anotherclass/repositories" | jq '.[].name'

# 태그(아티팩트) 목록
curl -s -u admin:'<비밀번호>' --cacert /data/cert/ca.crt \
  "https://${HARBOR_DOMAIN}/api/v2.0/projects/anotherclass/repositories/nginx/artifacts?with_tag=true" \
  | jq '.[].tags[].name'
```

> 저장소 이름에 `/` 가 들어가면 API 경로에서 `%2F` 로 인코딩해야 합니다. (예: `app/backend` → `app%2Fbackend`)

### 7-6. pull 되돌려 확인

```bash
docker rmi ${HARBOR_DOMAIN}/anotherclass/nginx:1.27-alpine
docker pull ${HARBOR_DOMAIN}/anotherclass/nginx:1.27-alpine
```

---

## 8. 쿠버네티스 클러스터에서 이 Harbor 쓰기

compose 로 띄운 Harbor 를 별도 호스트의 쿠버네티스에서 쓰는 경우입니다.

```bash
# (모든 워커 노드에서) CA 등록 + 호스트명 해석
sudo scp/cp ca.crt /usr/local/share/ca-certificates/harbor-ca.crt
sudo update-ca-certificates
echo "192.168.0.40 harbor.local" | sudo tee -a /etc/hosts
sudo systemctl restart containerd

# (마스터에서) imagePullSecret 생성
kubectl -n anotherclass-221 create secret docker-registry harbor-cred \
  --docker-server=harbor.local \
  --docker-username=admin \
  --docker-password='Harbor12345'
```

Deployment 에 적용:

```yaml
    spec:
      imagePullSecrets:
        - name: harbor-cred
      containers:
        - name: api-tester-2214
          image: harbor.local/anotherclass/api-tester:v1.0.0
```

> 계정은 admin 대신 **프로젝트 로봇 계정(Robot Account)** 을 쓰세요. Harbor UI 의 `Projects > 프로젝트 > Robot Accounts`.

---

## 9. 운영 명령어

installer 가 `/opt/harbor/docker-compose.yml` 을 만들어 두므로, 이후에는 일반 compose 명령으로 다룹니다.

```bash
cd /opt/harbor

# 상태 / 로그
sudo docker compose ps
sudo docker compose logs -f core
sudo docker compose logs -f proxy      # nginx 는 container_name, 서비스명은 proxy

# 정지 / 기동
sudo docker compose stop
sudo docker compose start

# 완전히 내렸다 올리기 (데이터는 /data 에 남음)
sudo docker compose down
sudo docker compose up -d
```

### 설정 변경 (harbor.yml 수정 후)

`harbor.yml` 만 고치면 반영되지 않습니다. `prepare` 로 설정을 다시 생성해야 합니다.

```bash
cd /opt/harbor
sudo vi harbor.yml
sudo docker compose down -v
sudo ./prepare --with-trivy
sudo docker compose up -d
```

### 인증서 갱신

```bash
# 새 인증서를 /data/cert 에 덮어쓴 뒤
cd /opt/harbor
sudo docker compose down -v
sudo ./prepare --with-trivy
sudo docker compose up -d
```

### 부팅 시 자동 시작

installer 가 생성하는 `docker-compose.yml` 의 각 서비스에 `restart: always` 가 들어 있어, Docker 데몬만 활성화돼 있으면 자동으로 올라옵니다.

```bash
sudo systemctl is-enabled docker    # enabled 확인
```

### 버전 업그레이드 (예: 2.15.x → 상위 버전)

```bash
cd /opt/harbor
sudo docker compose down

# 1) 백업
sudo cp -r /opt/harbor /opt/harbor-backup-$(date +%F)
sudo tar czf /backup/harbor-data-$(date +%F).tgz /data/database /data/registry

# 2) 새 installer 내려받기
cd /opt
sudo curl -LO https://github.com/goharbor/harbor/releases/download/vX.Y.Z/harbor-offline-installer-vX.Y.Z.tgz
sudo tar xzvf harbor-offline-installer-vX.Y.Z.tgz -C /opt --one-top-level=harbor-new

# 3) 설정 마이그레이션 (버전 태그는 새 버전으로)
sudo docker run -it --rm -v /:/hostfs goharbor/prepare:vX.Y.Z migrate \
  -i /opt/harbor/harbor.yml

# 4) 새 버전으로 설치
sudo cp /opt/harbor/harbor.yml /opt/harbor-new/harbor.yml
cd /opt/harbor-new && sudo ./install.sh --with-trivy
```

### 백업 대상

| 경로 | 내용 |
|---|---|
| `/data/database` | PostgreSQL (프로젝트/사용자/권한/태그 메타데이터) |
| `/data/registry` | 이미지 실데이터 |
| `/data/redis`, `/data/job_logs` | 캐시/작업로그 |
| `/data/cert` | 인증서 (분실하면 클라이언트 신뢰 설정 전부 재작업) |
| `/opt/harbor/harbor.yml` | 설정 |

---

## 10. 트러블슈팅

| 증상 | 원인 / 해결 |
|---|---|
| `./install.sh` 가 hostname 관련 에러 | `harbor.yml` 의 `hostname` 이 `localhost`/`127.0.0.1`. 실제 접속 주소로 변경 |
| `Need to install docker-compose...` | `docker-compose-plugin` 미설치. `docker compose version` 확인 |
| Compose 버전이 v5.x 로 나옴 | 정상입니다. installer 의 `check_dockercompose` 는 `docker compose version` 이 성공하기만 하면 되고 상한 버전 검사가 없습니다. Harbor 가 생성하는 compose 파일도 최상위 `version:` 키 없이 `services:` 로 시작하는 최신 문법이라 v5 와 호환됩니다 |
| `--with-notary` / `--with-chartmuseum` 에러 | 제거된 옵션. `--with-trivy` 만 사용 |
| `harbor-db` 가 계속 재시작 | `/data/database` 권한/잔여 데이터 문제. 재설치 시 `sudo rm -rf /data/database` (데이터 삭제 주의) |
| `nginx` 컨테이너가 뜨자마자 종료 | 인증서 경로 오타 또는 키 권한. `docker compose logs proxy` 확인 (컨테이너 이름은 `nginx` 지만 **서비스명은 `proxy`**) |
| `tls: failed to verify certificate: x509: certificate is valid for A, not B` | 인증서 SAN 이 실제 접속 주소와 다름. 12장 참고 — 서버 인증서를 올바른 CN/SAN 으로 재발급한 뒤 **`./prepare` 재실행**까지 해야 반영됨 |
| 80/443 포트 바인딩 실패 | 다른 웹서버 점유. `sudo ss -tlnp \| grep -E ':80\|:443'` 로 확인 후 정지 |
| `connection refused` | TLS 이전 단계, 즉 **포트에 아무것도 리스닝하지 않는 상태**입니다. `docker compose ps` 로 `proxy` 기동 확인. `systemctl restart docker` 직후라면 Harbor 컨테이너가 다시 뜨는 데 1~3분 걸립니다 |
| `x509: certificate signed by unknown authority` | 7단계 CA 등록 누락, 또는 서버 인증서를 서명한 CA 와 클라이언트가 신뢰하는 CA 가 다름. 아래 "정밀 진단" 참고 |
| `doesn't contain any IP SANs` | IP 로 접속 중인데 SAN 에 IP 없음. 2-3 의 `IP.1` 추가 후 재발급 |
| `unauthorized: unauthorized to access repository` | 프로젝트 없음 또는 권한 없음. UI 에서 프로젝트 생성 |
| `push access denied ... no basic auth credentials` | 권한 문제가 아니라 **자격증명이 전송되지 않은 것**. 아래 "no basic auth credentials" 참고 |
| push 시 `413 Request Entity Too Large` | 앞단 리버스 프록시의 body size 제한. `client_max_body_size 0;` 설정 |
| harbor.yml 을 고쳤는데 반영 안 됨 | `./prepare` 재실행 필요 (9장 "설정 변경") |
| 디스크가 꽉 참 | UI 의 `Administration > Garbage Collection` 실행 + 프로젝트 보존 정책(Tag Retention) 설정 |

### `x509: certificate signed by unknown authority` 정밀 진단

"CA 를 등록했는데도" 이 오류가 난다면, 대개 **서버가 내미는 인증서를 서명한 CA** 와 **클라이언트가 신뢰하는 CA** 가 서로 다른 것입니다. 인증서를 재발급하는 과정에서 CA(`ca.key`/`ca.crt`)까지 새로 만들면 흔히 발생합니다.

아래 4개를 순서대로 확인하면 원인이 바로 나옵니다.

```bash
export HARBOR_HOST=23.45.124.158

# ① 서버가 실제로 내미는 인증서의 발급자(issuer)
openssl s_client -connect ${HARBOR_HOST}:443 </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -issuer -ext subjectAltName

# ② 내가 가진 CA 의 subject 와 지문
sudo openssl x509 -in /data/cert/ca.crt -noout -subject -fingerprint -sha256

# ③ Docker 가 참조하는 CA 의 지문 (②와 같아야 함)
sudo openssl x509 -in /etc/docker/certs.d/${HARBOR_HOST}/ca.crt -noout -subject -fingerprint -sha256

# ④ 이 CA 로 서버 인증서가 실제 검증되는지
openssl s_client -connect ${HARBOR_HOST}:443 -CAfile /data/cert/ca.crt </dev/null 2>&1 \
  | grep -E "Verify return code"
```

- ④ 가 `Verify return code: 0 (ok)` 인데도 `docker login` 이 실패하면 → **Docker 쪽 경로 문제** (아래 원인 A/B)
- ④ 가 `unable to get local issuer certificate` 등이면 → **CA 불일치** (원인 C)

| 원인 | 확인 방법 | 해결 |
|---|---|---|
| **A. certs.d 디렉터리 이름이 접속 주소와 다름** | `ls /etc/docker/certs.d/` | 디렉터리명은 `docker login` 에 쓰는 문자열과 **정확히** 같아야 합니다. `23.45.124.158` 로 로그인하면 `/etc/docker/certs.d/23.45.124.158/`. 443 이 아닌 포트를 쓰면 `주소:포트` 로 |
| **B. 파일명이 `ca.crt` 가 아님 / 내용이 CA 가 아님** | ③ 명령 실행 | 파일명은 반드시 `ca.crt`. 서버 인증서(`harbor.crt`)를 복사해 넣은 경우가 많은데, `-subject` 에 `CN=harbor-ca` 가 나와야 정상 |
| **C. CA 를 다시 만들어 지문이 달라짐** | ②와 ③, 그리고 ①의 issuer 비교 | 아래 절차로 재배포 |
| **D. OS 신뢰 저장소에 예전 CA 가 남음** | `ls /usr/local/share/ca-certificates/` | 예전 파일 삭제 후 `sudo update-ca-certificates --fresh` |

**C/D 해결 (현재 CA 를 다시 배포)**

```bash
# Docker 용
sudo mkdir -p /etc/docker/certs.d/${HARBOR_HOST}
sudo cp /data/cert/ca.crt /etc/docker/certs.d/${HARBOR_HOST}/ca.crt

# OS 신뢰 저장소 갱신 (예전 CA 제거 후 재등록)
sudo rm -f /usr/local/share/ca-certificates/harbor-ca.crt
sudo cp /data/cert/ca.crt /usr/local/share/ca-certificates/harbor-ca.crt
sudo update-ca-certificates --fresh

docker login ${HARBOR_HOST} -u admin
```

> **`systemctl restart docker` 는 되도록 하지 마세요.**
> `/etc/docker/certs.d/` 변경은 대개 데몬 재시작 없이 반영됩니다. 반면 Docker 데몬을 재시작하면 그 위에 떠 있는 **Harbor 컨테이너 전체가 함께 내려갔다 올라오고, 완전히 기동될 때까지 1~3분간 `connection refused` 가 납니다.**
> OS 신뢰 저장소(`update-ca-certificates`)를 바꿔서 굳이 재시작해야 한다면, 아래로 기동을 확인한 뒤 로그인하세요.
>
> ```bash
> sudo docker compose -f /opt/harbor/docker-compose.yml ps    # proxy 가 Up (healthy)
> sudo ss -tlnp | grep -E ':443|:80'                          # 443 LISTEN 확인
> ```

> 인증서를 다시 만들 때는 **CA 는 건드리지 말고 서버 인증서만 재발급**하세요(12장). CA 를 새로 만들면 이미 배포한 모든 클라이언트·노드에 다시 배포해야 합니다.

### `no basic auth credentials`

```
push access denied, repository does not exist or may require authorization:
authorization failed: no basic auth credentials
```

로그인은 성공했는데 push 시 자격증명을 못 찾는 상황입니다. 권한 문제가 아닙니다.

| 원인 | 확인 | 해결 |
|---|---|---|
| **A. `sudo` 로 push** (가장 흔함) | `docker login` 은 실행 사용자의 `~/.docker/config.json` 에 저장되고, `sudo docker push` 는 `/root/.docker/config.json` 을 봅니다 | `sudo` 없이 push 하거나, `sudo docker login` 으로 root 에도 로그인 |
| **B. 로그인 주소 ≠ 태그의 주소** | `cat ~/.docker/config.json \| jq '.auths \| keys'` 와 `docker images` 비교 | `auths` 키와 이미지 이름의 레지스트리 부분이 **글자 그대로** 같아야 합니다. `호스트` 로 로그인하고 `호스트:443` 으로 태그하면 별개 레지스트리로 취급됩니다 |
| **C. 프로젝트 없음** | `curl -s -u admin:'<PW>' --cacert /data/cert/ca.crt https://${HARBOR_DOMAIN}/api/v2.0/projects \| jq '.[].name'` | 7-2 로 프로젝트 생성 |

확실하게 초기화하려면:

```bash
docker logout ${HARBOR_DOMAIN}
docker login  ${HARBOR_DOMAIN} -u admin
docker push   ${HARBOR_DOMAIN}/anotherclass/myapp:1.0
```

`sudo` 없이 `permission denied while trying to connect to the Docker daemon` 이 나면 docker 그룹이 반영되지 않은 것입니다.

```bash
sudo usermod -aG docker $USER
newgrp docker        # 또는 재로그인
```

### 로그인 계정

초기 계정은 `admin` / `harbor.yml` 의 `harbor_admin_password` 값입니다(기본 `Harbor12345`). `admin/admin` 은 동작하지 않습니다.

```bash
grep -n "^harbor_admin_password:" /opt/harbor/harbor.yml
```

비밀번호를 잊었다면 UI 로그인 후 변경하거나, DB 에서 초기화해야 합니다(재설치가 더 빠릅니다).

### 로그 위치

```bash
sudo docker compose -f /opt/harbor/docker-compose.yml logs --tail=200
sudo ls /var/log/harbor/          # 컴포넌트별 로그 파일
```

---

## 11. 공인 IP 에 노출하는 경우

사설망(192.168.x.x)이 아니라 **인터넷에서 바로 닿는 공인 IP** 에 Harbor 를 올린다면, 값만 바꾸는 걸로 끝내면 안 됩니다. 컨테이너 레지스트리는 자동 스캐너의 단골 표적이고, 기본 계정이 뚫리면 이미지에 악성 레이어를 넣어 배포 파이프라인 전체가 오염됩니다.

### 11-1. 내 IP 구성 먼저 확인

```bash
ip -4 addr show          # NIC 에 실제로 붙어 있는 주소
curl -s https://ifconfig.me; echo    # 외부에서 보이는 주소
```

두 값이 다르면 클라우드(1:1 NAT) 환경입니다. 이때도 **`hostname` 에는 외부에서 보이는 공인 IP** 를 넣어야 하고, 클라우드 보안그룹에서 80/443 을 별도로 열어야 합니다.

### 11-2. 설정값 (예: `23.45.124.158`)

```bash
export HARBOR_HOST=23.45.124.158
```

| 위치 | 값 |
|---|---|
| 인증서 CN | `CN=23.45.124.158` |
| 인증서 SAN | `IP.1=23.45.124.158` (DNS 항목 불필요) |
| `harbor.yml` | `hostname: 23.45.124.158` |
| Docker CA 경로 | `/etc/docker/certs.d/23.45.124.158/ca.crt` |
| 이미지 태그 | `23.45.124.158/library/nginx:1.27-alpine` |

2단계 인증서 생성 시 `v3.ext` 의 `[alt_names]` 는 IP 만 넣으면 됩니다.

```bash
[alt_names]
IP.1=23.45.124.158
```

> IP 로 접속할 때 SAN 에 `DNS.1` 만 있고 `IP.1` 이 없으면 `doesn't contain any IP SANs` 오류가 납니다.

### 11-3. 설치 전에 반드시 바꿀 값

`harbor.yml` 을 저장하기 **전에** 아래 두 개를 강한 값으로 교체하세요. `harbor_admin_password` 는 최초 설치 때만 반영되므로, 나중에 파일만 고쳐도 소용없습니다.

```yaml
harbor_admin_password: <최소 16자 랜덤 문자열>
database:
  password: <최소 16자 랜덤 문자열>
```

```bash
# 랜덤 비밀번호 생성 예시
openssl rand -base64 24
```

### 11-4. 설치 후 UI 에서 잠그기

`Administration > Configuration` 에서:

| 항목 | 설정 |
|---|---|
| Allow self-registration | **해제** (아무나 계정 생성 못 하도록) |
| Project creation restriction | **Admin only** |
| 기본 `library` 프로젝트 | Public 체크 **해제** (익명 pull 차단) |
| Token expiration | 기본 30분 유지 또는 축소 |

이미지를 주고받는 계정은 admin 대신 **프로젝트 로봇 계정(Robot Account)** 을 쓰고, 권한은 필요한 프로젝트의 pull/push 로만 제한하세요.

### 11-5. 방화벽으로 접근 소스 제한

가능하면 아무나 접속하지 못하게 소스 IP 를 제한하는 게 가장 효과적입니다. **SSH 규칙을 먼저 넣어야 접속이 끊기지 않습니다.**

```bash
sudo ufw allow 22/tcp                                    # 이걸 먼저!
sudo ufw allow from <사무실공인IP>/32 to any port 443 proto tcp
sudo ufw allow from <CI서버IP>/32   to any port 443 proto tcp
sudo ufw default deny incoming
sudo ufw enable
sudo ufw status numbered
```

전체 공개가 불가피하다면 최소한 로그를 주기적으로 확인하세요.

```bash
sudo docker compose -f /opt/harbor/docker-compose.yml logs core | grep -i "login\|401\|403"
```

### 11-6. 인증서 선택

공인 IP 가 있다면 자체서명 말고 신뢰되는 인증서를 쓸 수 있습니다.

| 방식 | 조건 | 장단점 |
|---|---|---|
| **자체서명 + IP SAN** (2단계) | 없음 | 가장 간단. 대신 **모든 클라이언트에 CA 배포 필요**, 브라우저 경고 |
| **도메인 + Let's Encrypt** (권장) | 도메인 필요 | 90일 인증서, `certbot renew` 자동 갱신. CA 배포 불필요 |
| **IP 인증서 + Let's Encrypt** | 도메인 없이 공인 IP만 | 2026년 1월 GA. 다만 **유효기간이 160시간(약 6일)** 이라 자동 갱신 파이프라인이 필수고, HTTP-01 검증이 Harbor 의 80 포트와 충돌해 손이 많이 갑니다 |

도메인이 있다면 두 번째가 압도적으로 편합니다.

```bash
sudo apt-get install -y certbot
sudo docker compose -f /opt/harbor/docker-compose.yml stop nginx   # 80 포트 비우기
sudo certbot certonly --standalone -d harbor.example.com
# /etc/letsencrypt/live/harbor.example.com/{fullchain.pem,privkey.pem}
```

`harbor.yml` 을 아래처럼 바꾸고 9장의 "설정 변경" 절차(`down -v` → `prepare` → `up -d`)를 수행합니다.

```yaml
hostname: harbor.example.com
https:
  port: 443
  certificate: /etc/letsencrypt/live/harbor.example.com/fullchain.pem
  private_key: /etc/letsencrypt/live/harbor.example.com/privkey.pem
```

갱신 후에는 nginx 컨테이너를 재시작해야 새 인증서가 적용됩니다.

```bash
sudo certbot renew --deploy-hook \
  "docker compose -f /opt/harbor/docker-compose.yml restart proxy"
```

### 11-7. 공개 노출 시 추가 권장

- Harbor 를 정기적으로 업그레이드 (레지스트리 CVE 는 자주 나옵니다)
- `Administration > Garbage Collection` 과 Tag Retention 정책 설정 — 디스크가 꽉 차면 서비스가 멈춥니다
- 가능하면 **VPN 또는 사설망 뒤로 옮기고**, 외부 접근이 필요한 CI 만 소스 IP 를 열어주는 구성

---

## 12. 접속 주소(hostname / IP)를 바꿀 때

이미 설치한 Harbor 의 주소를 바꾸면 아래 오류가 납니다.

```
tls: failed to verify certificate: x509: certificate is valid for 192.168.0.40, not 23.45.124.158
```

인증서 SAN 에 새 주소가 없어서 나는 것이고, **CA 는 그대로 두고 서버 인증서만 재발급**하면 됩니다. CA 가 바뀌지 않으므로 이미 `ca.crt` 를 배포해 둔 클라이언트는 다시 손댈 필요가 없습니다.

```bash
export HARBOR_HOST=23.45.124.158
cd /data/cert

# 12-1. 기존 CA(ca.key, ca.crt)를 재사용해 서버 인증서만 다시 발급
sudo openssl genrsa -out harbor.key 4096
sudo openssl req -sha512 -new \
  -key harbor.key -out harbor.csr \
  -subj "/C=KR/ST=Seoul/L=Seoul/O=anotherclass/OU=devops/CN=${HARBOR_HOST}"

sudo tee v3.ext > /dev/null <<EOF
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage=digitalSignature,nonRepudiation,keyEncipherment,dataEncipherment
extendedKeyUsage=serverAuth
subjectAltName=@alt_names

[alt_names]
IP.1=${HARBOR_HOST}
EOF

sudo openssl x509 -req -sha512 -days 3650 \
  -extfile v3.ext \
  -CA ca.crt -CAkey ca.key -CAcreateserial \
  -in harbor.csr -out harbor.crt

# 새 주소가 SAN 에 들어갔는지 확인
sudo openssl x509 -in harbor.crt -noout -text | grep -A1 "Subject Alternative Name"
```

```bash
# 12-2. harbor.yml 의 hostname 변경
sudo sed -i "s|^hostname: .*|hostname: ${HARBOR_HOST}|" /opt/harbor/harbor.yml
grep -n "^hostname:" /opt/harbor/harbor.yml
```

```bash
# 12-3. prepare 재실행 후 재기동  ← 이 단계를 빠뜨리면 반영되지 않음
cd /opt/harbor
sudo docker compose down -v
sudo ./prepare --with-trivy
sudo docker compose up -d
```

> nginx 컨테이너는 `harbor.yml` 의 인증서 경로를 직접 읽지 않고 `prepare` 가 복사해 둔 `/data/secret/cert/` 를 봅니다. 그래서 `/data/cert/harbor.crt` 만 교체하면 예전 인증서가 계속 나옵니다.
> `down -v` 는 익명 볼륨만 지웁니다. Harbor 데이터는 `/data` 바인드 마운트에 있어 안전합니다(공식 재설정 절차와 동일).

```bash
# 12-4. 실제로 어떤 인증서가 서비스되는지 확인
openssl s_client -connect ${HARBOR_HOST}:443 </dev/null 2>/dev/null \
  | openssl x509 -noout -subject -ext subjectAltName
```

```bash
# 12-5. Docker 클라이언트의 CA 경로를 새 주소로 (디렉터리 이름 = 접속 주소)
sudo mkdir -p /etc/docker/certs.d/${HARBOR_HOST}
sudo cp /data/cert/ca.crt /etc/docker/certs.d/${HARBOR_HOST}/ca.crt
sudo rm -rf /etc/docker/certs.d/192.168.0.40 /etc/docker/certs.d/harbor.local   # 예전 항목 정리
sudo systemctl restart docker

docker login ${HARBOR_HOST} -u admin
```

이미지 태그의 레지스트리 주소도 새 주소로 바꿔야 합니다.

```bash
docker tag  nginx:1.27-alpine ${HARBOR_HOST}/library/nginx:1.27-alpine
docker push ${HARBOR_HOST}/library/nginx:1.27-alpine
```

---

## 13. 포트 변경

포트는 **`/opt/harbor/harbor.yml` 한 곳**에서만 정의합니다. `docker-compose.yml` 은 `prepare` 가 이 값으로 생성하므로 직접 고치지 마세요(재실행하면 덮어써집니다).

```yaml
# /opt/harbor/harbor.yml
http:
  port: 8080          # 호스트에 노출할 HTTP 포트

https:
  port: 8443          # 호스트에 노출할 HTTPS 포트
  certificate: /data/cert/harbor.crt
  private_key: /data/cert/harbor.key
```

컨테이너 내부는 항상 8080/8443 이고, 이 값이 **호스트 쪽 포트**로 매핑됩니다.

```bash
cd /opt/harbor
sudo vi harbor.yml
sudo docker compose down -v
sudo ./prepare --with-trivy
sudo docker compose up -d

# 확인
sudo ss -tlnp | grep -E ':8080|:8443'
```

### 포트를 바꾸면 함께 바뀌는 것

| 항목 | 443 일 때 | 8443 으로 바꾸면 |
|---|---|---|
| 브라우저 | `https://23.45.124.158` | `https://23.45.124.158:8443` |
| `docker login` | `docker login 23.45.124.158` | `docker login 23.45.124.158:8443` |
| CA 경로 | `/etc/docker/certs.d/23.45.124.158/` | `/etc/docker/certs.d/23.45.124.158:8443/` |
| 이미지 태그 | `23.45.124.158/proj/app:1.0` | `23.45.124.158:8443/proj/app:1.0` |
| 방화벽 | 443 허용 | 8443 허용 |

- **인증서는 다시 만들 필요 없습니다.** 포트는 인증서 검증 대상이 아닙니다(SAN 은 호스트명/IP 만 봄).
- **`external_url` 도 설정할 필요 없습니다.** `prepare` 가 포트가 443/80 이 아니면 자동으로 `https://호스트:포트` 형태로 붙여줍니다. `external_url` 은 앞단에 별도 리버스 프록시/LB 를 두어 외부 주소가 다를 때만 씁니다.

> 여러 사람이 같이 쓸 목적이라면 **443 을 그대로 두는 쪽을 권합니다.** 이미지 태그에 포트가 안 붙어서 짧고, 팀원 PC 의 CA 디렉터리 이름도 단순해집니다.

---

## 14. 같은 네트워크의 다른 사용자에게 개방하기

Harbor 는 이미 `0.0.0.0` 에 바인딩되어 있어 서버 설정을 바꿀 것은 없습니다. 필요한 건 **① 네트워크 도달성 ② CA 배포 ③ 계정 발급** 세 가지입니다.

### 14-1. 네트워크 도달성

```bash
# 모든 인터페이스에서 듣고 있는지 확인 (0.0.0.0:443 이어야 함)
sudo ss -tlnp | grep -E ':443|:80'

# 방화벽에 사내 대역 허용 (SSH 규칙 먼저!)
sudo ufw allow 22/tcp
sudo ufw allow from 192.168.0.0/24 to any port 443 proto tcp
sudo ufw status numbered
```

클라우드 VM 이라면 **보안그룹/방화벽 규칙도 별도로** 열어야 합니다.

임직원 PC 에서 확인:

```bash
# macOS / Linux
curl -kI https://23.45.124.158

# Windows PowerShell
Test-NetConnection 23.45.124.158 -Port 443
```

### 14-2. CA 인증서 배포 (자체서명이면 필수)

`ca.crt` 를 사내 공유 드라이브 등으로 배포합니다.

배포해야 하는 것은 **`ca.crt` 하나뿐**입니다. TLS 핸드셰이크에서 서버가 자기 인증서(`harbor.crt`)를 매번 클라이언트로 보내주기 때문에, 클라이언트는 그것이 신뢰하는 CA 로 서명되었는지만 확인하면 됩니다.

| 파일 | 배포 | 설명 |
|---|---|---|
| `ca.crt` | **배포 O** | 클라이언트가 서버 인증서 검증에 사용. 공개해도 안전 |
| `harbor.crt` | 불필요 | 서버가 핸드셰이크 때 자동 전송 |
| `harbor.key` | **절대 금지** | 서버 개인키. 유출 시 트래픽 복호화·서버 위장 가능 |
| `ca.key` | **절대 금지** | CA 개인키. 유출 시 우리 CA 이름으로 아무 인증서나 위조 가능 |

**Linux**

```bash
sudo mkdir -p /etc/docker/certs.d/23.45.124.158
sudo cp ca.crt /etc/docker/certs.d/23.45.124.158/ca.crt

sudo cp ca.crt /usr/local/share/ca-certificates/harbor-ca.crt
sudo update-ca-certificates
```

**macOS**

```bash
sudo security add-trusted-cert -d -r trustRoot \
  -k /Library/Keychains/System.keychain ca.crt
# 이후 Docker Desktop 재시작
```

**Windows** (관리자 PowerShell)

```powershell
certutil -addstore -f "ROOT" ca.crt
# 이후 Docker Desktop 재시작
```

브라우저 경고도 이 작업으로 함께 사라집니다.

각 PC 에서 확인:

```bash
docker login 23.45.124.158 -u <본인계정>
```

### 14-2-1. 오류 메시지로 어느 단계에서 막혔는지 구분하기

연결은 `TCP → TLS 핸드셰이크 → 인증서 검증 → 로그인 인증` 순서로 진행됩니다. 메시지를 보면 어느 단계인지 바로 알 수 있습니다.

```bash
nc -zv <주소> 443            # TCP 까지만 확인
curl -vI https://<주소>      # TLS·인증서까지 확인
```

| 메시지 | 막힌 단계 | 확인할 것 |
|---|---|---|
| `connection refused` | TCP | 포트에 리스닝이 없음. **인증서와 무관합니다.** 서버에서 `docker compose ps` 와 `ss -tlnp` 로 실제 포트 확인. `harbor.yml` 의 포트를 바꿨다면 클라이언트 주소에도 포트를 붙여야 함 |
| `connection timed out` | TCP | 방화벽 DROP(ufw 허용 대역, 클라우드 보안그룹) 또는 라우팅 |
| `x509: certificate signed by unknown authority` | 인증서 검증 | CA 미배포/불일치 (10장 정밀 진단) |
| `x509: certificate is valid for A, not B` | 인증서 검증 | SAN 불일치 (12장) |
| `unauthorized` / `no basic auth credentials` | 인증 | 계정·권한 또는 자격증명 전달 문제 (10장) |

즉 **CA 를 배포한 뒤에 `connection refused` 가 뜬다면, 그것은 CA 작업과 관련 없는 별개의 네트워크 문제**입니다.

### 14-3. 사용자 계정 발급

**admin 계정을 공유하지 마세요.** 사람마다 계정을 만들고 프로젝트 단위로 권한을 줍니다.

1. `Administration > Users > NEW USER` 로 계정 생성
2. `Projects > 프로젝트 > Members > + USER` 로 멤버 추가하고 역할 지정

| 역할 | 권한 |
|---|---|
| Limited Guest | 자기가 올린 것만 pull |
| Guest | pull |
| Developer | pull + push |
| Maintainer | Developer + 스캔/태그 삭제 |
| Project Admin | 멤버 관리까지 |

- 개발자에게는 보통 **Developer**, 배포만 하는 쪽은 **Guest** 면 충분합니다.
- Jenkins 같은 CI 는 사람 계정 대신 **Robot Account** (`Projects > 프로젝트 > Robot Accounts`) 를 쓰세요. 권한을 프로젝트/동작 단위로 좁힐 수 있고 사람 퇴사와 무관해집니다.
- 인원이 많으면 `Administration > Configuration > Authentication` 에서 **LDAP/AD 또는 OIDC 연동**이 훨씬 편합니다.
- `Allow self-registration` 은 꺼두고 admin 이 발급하는 방식을 권합니다(11-4).

### 14-4. IP 대신 이름으로 접속하게 하려면

IP 를 그대로 안내해도 되지만, 서버 주소가 바뀌면 모든 PC 의 CA 디렉터리와 이미지 태그를 고쳐야 합니다. 사내 DNS 에 이름을 하나 등록해 두는 편이 낫습니다.

```
harbor.mycompany.local  →  23.45.124.158
```

이때는 인증서 SAN 에 그 이름을 넣어 **서버 인증서를 재발급**해야 합니다(12장 절차, CA 는 그대로 재사용).

```bash
[alt_names]
DNS.1=harbor.mycompany.local
IP.1=23.45.124.158
```

DNS 와 IP 를 모두 SAN 에 넣어 두면 두 방식 다 동작합니다.

---

## 15. 취약점 스캔 (Trivy)

### 15-1. Harbor 의 Trivy 는 호스트의 trivy CLI 와 무관합니다

Harbor 는 `trivy-adapter` **컨테이너**로 스캔합니다. 호스트에 `trivy` 명령을 설치했는지 여부는 전혀 영향이 없습니다.

```bash
sudo docker compose -f /opt/harbor/docker-compose.yml ps | grep trivy
```

`trivy-adapter` 가 목록에 없다면 설치 시 `--with-trivy` 를 빠뜨린 것입니다.

```bash
cd /opt/harbor
sudo docker compose down
sudo ./prepare --with-trivy
sudo docker compose up -d
```

UI 의 `Administration > Interrogation Services > Scanners` 에 **Trivy** 가 `Default` / `Healthy` 로 등록되어 있어야 합니다.

### 15-2. "취약점이 스캔되지 않았음(Not Scanned)" 은 오류가 아닙니다

**Harbor 는 push 시 자동으로 스캔하지 않습니다.** 기본값이 "아직 스캔하지 않음" 이므로, 스캔을 명시적으로 실행해야 결과가 나옵니다.

| 방법 | 위치 |
|---|---|
| 수동 스캔 | 프로젝트 > 저장소 > 아티팩트 선택 > `SCAN` |
| push 시 자동 스캔 | `Projects > 프로젝트 > Configuration > Automatically scan images on push` |
| 전체 스캔 / 스케줄 | `Administration > Interrogation Services > Vulnerability` > `SCAN NOW` 또는 스케줄 지정 |

> 자동 스캔 옵션은 **이후에 push 되는 이미지에만** 적용됩니다. 기존 이미지는 전체 스캔을 한 번 돌려야 합니다.

API 로 실행하려면:

```bash
curl -u admin:'<PW>' --cacert /data/cert/ca.crt -X POST \
  "https://${HARBOR_DOMAIN}/api/v2.0/projects/anotherclass/repositories/myapp/artifacts/1.0/scan"

curl -s -u admin:'<PW>' --cacert /data/cert/ca.crt \
  "https://${HARBOR_DOMAIN}/api/v2.0/projects/anotherclass/repositories/myapp/artifacts/1.0?with_scan_overview=true" \
  | jq '.scan_overview'
```

### 15-3. 스캔이 실패할 때

```bash
sudo docker compose -f /opt/harbor/docker-compose.yml logs trivy-adapter --tail=100
```

| 로그 | 원인 / 해결 |
|---|---|
| `failed to download vulnerability DB` | `ghcr.io` 접근 차단. 방화벽/프록시 확인 |
| `TOOMANYREQUESTS` | GitHub 익명 요청 한도(시간당 60회) 초과. `harbor.yml` 에 `trivy.github_token` 설정 시 5000회로 상향 |
| 스캔이 계속 진행 중 | 큰 이미지에서 `trivy.timeout`(기본 `5m0s`) 초과. 값을 늘림(상한 30분) |
| OOMKilled | 메모리 부족. 노드 메모리 증설 또는 `trivy.enabled: false` |

폐쇄망이라면 DB 를 수동 배치하고 갱신을 끕니다.

```yaml
trivy:
  skip_update: true
  skip_java_db_update: true
  offline_scan: true
```

설정 변경 후에는 항상 `down -v` → `./prepare --with-trivy` → `up -d` 를 수행해야 반영됩니다.

### 15-4. 로컬 `trivy` CLI 결과와 개수가 다른 이유

- 취약점 DB 스냅샷 시점이 서로 다름
- Harbor 기본값은 `security_check: vuln` — secret/misconfiguration 검사 미포함
- `ignore_unfixed: true` 로 두면 패치가 없는 취약점은 표시되지 않음

### 15-5. 이미지가 아닌 아티팩트(라이브러리·실행파일)는 스캔되지 않습니다

Harbor 2.0 부터 스캐너 어댑터가 선언한 `consumes_mime_types` 로 처리 가능 여부를 판단하는데, Trivy 어댑터는 **컨테이너 이미지 매니페스트만** 선언합니다.

| 아티팩트 | 저장 | 스캔 |
|---|---|---|
| 컨테이너 이미지 | O | **O** |
| OCI image index (멀티아키) | O | O (하위 이미지 결과 합산) |
| Helm 차트 (OCI) | O | **X** |
| ORAS 로 올린 일반 파일 (jar, 바이너리, tar) | O | **X** |

ORAS 로 파일을 **보관하는 것은 되지만 스캔 버튼은 동작하지 않습니다.** 대안은 셋입니다.

**① 이미지로 감싸서 push** — Harbor 안에서 결과를 보고 싶을 때

```dockerfile
FROM alpine:3.20
COPY libs/ /opt/libs/
```

```bash
docker build -t ${HARBOR_DOMAIN}/security/libs-audit:2026-08 .
docker push ${HARBOR_DOMAIN}/security/libs-audit:2026-08
# UI 에서 SCAN
```

Trivy 가 이미지 내부의 jar/war, Go 바이너리, .NET, node_modules, 각종 lock 파일을 인식합니다.

**② CI 에서 Trivy CLI 직접 실행** — 본래 이 용도의 서브커맨드가 있습니다

```bash
trivy fs   ./libs                      # 디렉터리
trivy repo https://github.com/org/repo # 소스 저장소
trivy rootfs /path/to/extracted        # 풀어놓은 파일시스템
trivy sbom  sbom.json                  # SBOM

# 파이프라인 게이트로 쓰기
trivy fs --exit-code 1 --severity HIGH,CRITICAL .
```

**③ SBOM 관리** — Harbor 2.11+ 는 이미지에 대해 SBOM 생성(`GENERATE SBOM`)을 지원합니다. 이미지가 아닌 산출물은 CI 에서 SBOM 을 만들어 두고 `trivy sbom` 으로 검사합니다.

> **바이너리 자체의 한계**: 스캐너 종류와 무관하게, 실행파일에서 취약점을 찾으려면 파일 안에 의존성 메타데이터가 남아 있어야 합니다. `.jar`/`.war`(해시 조회), Go 바이너리(모듈 정보 내장), .NET·Node·Python 패키지는 탐지되지만 **일반 C/C++ 실행파일은 사실상 탐지되지 않습니다.** 이 경우 빌드 시점에 SBOM 을 생성해 두는 것 외에는 방법이 마땅치 않습니다.

---

## 완전 삭제

```bash
cd /opt/harbor
sudo docker compose down -v
sudo rm -rf /data          # 이미지·DB 전부 삭제됨. 주의!
sudo rm -rf /opt/harbor /var/log/harbor
```

## 참고

- [Harbor Installation and Configuration](https://goharbor.io/docs/2.15.0/install-config/)
- [goharbor/harbor 릴리즈](https://github.com/goharbor/harbor/releases)
- [Harbor 업그레이드 가이드](https://goharbor.io/docs/2.15.0/administration/upgrade/)
