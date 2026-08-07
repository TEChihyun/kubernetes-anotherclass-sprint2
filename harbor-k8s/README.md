# 베어메탈 Kubernetes + Harbor 구축 가이드

빈 서버에서 시작해 Harbor 컨테이너 레지스트리를 k8s 위에 올리고,
Jenkins 파이프라인이 이미지를 push/pull 할 수 있는 상태까지 만드는 절차.

```
harbor-k8s/
├── scripts/
│   ├── 00-node-prep.sh              # 모든 노드 공통 준비
│   └── 01-init-master.sh            # 마스터 초기화
├── manifests/
│   ├── calico-custom-resources.yaml # CNI
│   ├── metallb-pool.yaml            # LoadBalancer IP 풀
│   ├── cert-manager-issuer.yaml     # 사내 CA
│   └── harbor-cert.yaml             # Harbor TLS 인증서
└── values/
    └── harbor-values.yaml           # Harbor Helm values
```

---

## 베어메탈에서 추가로 해야 하는 일

클라우드에서 관리형으로 제공되던 것들을 직접 구성해야 합니다.
이 4개를 빠뜨리면 Harbor 설치가 중간에 멈춥니다.

| 필요한 것 | 클라우드 | 베어메탈 | 없으면 생기는 증상 |
|---|---|---|---|
| CNI | 자동 | Calico 직접 설치 | 노드가 계속 `NotReady` |
| StorageClass | 기본 제공 | local-path / Longhorn | PVC 가 계속 `Pending` |
| LoadBalancer | 자동 | **MetalLB** | Service 가 계속 `<pending>` |
| TLS 인증서 | ACM 등 | cert-manager 자체 CA | `docker login` 인증서 오류 |

---

## 0. 사전 준비

### 하드웨어

Harbor 는 컨테이너 9~10개(core, portal, registry, jobservice, redis,
postgres, trivy, exporter, nginx)로 구성됩니다. k8s 컨트롤 플레인까지 합치면:

| | 최소 | 권장 |
|---|---|---|
| CPU | 4 core | 8 core |
| RAM | 8 GB | 16 GB |
| 디스크 | 100 GB SSD | 500 GB+ SSD |

디스크는 이미지 개수가 아니라 **레이어 누적량**을 따릅니다. 넉넉히 잡으세요.

### 네트워크 설계 — 먼저 확정할 것

| 항목 | 예시값 | 조건 |
|---|---|---|
| 노드 IP | `192.168.56.105` | **고정 IP**. DHCP 로 두면 재부팅 시 클러스터가 깨진다 |
| Pod CIDR | `10.244.0.0/16` | 노드 대역과 **절대 겹치면 안 됨** |
| Service CIDR | `10.96.0.0/12` | 기본값 |
| MetalLB 풀 | `192.168.56.200-210` | 노드와 같은 L2, **DHCP 범위 밖** |
| Harbor 호스트명 | `harbor.anotherclass.lan` | TLS SAN 과 일치해야 함 |

> **가장 흔한 사고**: Calico 공식 예제의 기본 Pod CIDR 이 `192.168.0.0/16` 입니다.
> 노드가 `192.168.x.x` 대역이면 그대로 쓰는 순간 라우팅이 깨집니다.
> 이 가이드는 `10.244.0.0/16` 을 씁니다.

### 방화벽

랩이면 `ufw disable` 이 편합니다. 열어야 한다면:

| 포트 | 용도 |
|---|---|
| 6443/tcp | kube-apiserver |
| 2379-2380/tcp | etcd |
| 10250/tcp | kubelet |
| 10256/tcp | kube-proxy |
| 30000-32767/tcp | NodePort |
| 179/tcp, 4789/udp | Calico (BGP, VXLAN) |
| 7946/tcp+udp | MetalLB memberlist |

---

## 1. 노드 준비 (모든 노드)

```bash
sudo ./harbor-k8s/scripts/00-node-prep.sh
```

swap 해제, chrony 시간동기화, 커널 모듈, sysctl, containerd, kubeadm 을 설치합니다.

주의할 두 가지:

- **swap 은 반드시 꺼야 합니다.** kubelet 이 기동을 거부합니다.
- **containerd 의 `SystemdCgroup = true`** 를 빠뜨리면 `kubeadm init` 이
  "kubelet 대기 중" 에서 타임아웃납니다. 에러 메시지가 원인을 안 알려줘서
  헤매기 쉬운 부분입니다. 스크립트가 자동으로 처리합니다.
- **시간 동기화**는 베어메탈 특유의 함정입니다. 노드 간 시계가 틀어지면
  TLS 검증과 etcd 리더 선출이 깨지는데, 증상이 엉뚱하게 나타납니다.

---

## 2. 마스터 초기화

```bash
sudo NODE_IP=192.168.56.105 ./harbor-k8s/scripts/01-init-master.sh
```

끝나면 `kubeadm join ...` 명령이 출력되고 `/root/kubeadm-join.txt` 에도 저장됩니다.
워커를 붙일 거라면 각 워커에서 1단계를 먼저 돌린 뒤 이 명령을 실행하세요.

**단일 노드로 쓸 경우** taint 를 제거해야 워크로드가 스케줄됩니다.

```bash
kubectl taint nodes --all node-role.kubernetes.io/control-plane-
```

---

## 3. CNI (Calico)

이 시점까지 노드는 `NotReady` 입니다. **정상입니다.** CNI 를 깔아야 Ready 가 됩니다.

```bash
# 최신 버전 확인: https://github.com/projectcalico/calico/releases
CALICO_VER=v3.29.1

kubectl create -f https://raw.githubusercontent.com/projectcalico/calico/${CALICO_VER}/manifests/tigera-operator.yaml
kubectl create -f harbor-k8s/manifests/calico-custom-resources.yaml

kubectl get nodes -w        # Ready 로 바뀔 때까지
kubectl get pods -A
```

---

## 4. StorageClass

Harbor 는 PVC 를 5개(registry, database, redis, trivy, jobservice) 요구합니다.
StorageClass 가 없으면 **전부 `Pending` 으로 멈춥니다.**

### 단일 노드 — local-path (권장)

```bash
# 최신 버전 확인: https://github.com/rancher/local-path-provisioner/releases
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.31/deploy/local-path-storage.yaml

kubectl patch storageclass local-path \
  -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'

kubectl get sc
```

호스트 디렉토리를 그대로 씁니다. 단순하고 빠르지만 **복제가 없습니다.**
디스크가 죽으면 데이터도 같이 사라지므로 백업은 별도로 챙겨야 합니다.
`ReadWriteMany` 도 지원하지 않아 Harbor replica 를 늘릴 수 없습니다.

### 다중 노드 — Longhorn

```bash
# 전제: 모든 노드에 open-iscsi 설치 필요
sudo apt-get install -y open-iscsi nfs-common

helm repo add longhorn https://charts.longhorn.io && helm repo update
helm install longhorn longhorn/longhorn -n longhorn-system --create-namespace
```

3노드 이상에서 3중 복제가 됩니다. 노드가 죽어도 데이터가 살아남고 RWX 도 됩니다.
대신 리소스를 꽤 먹습니다. 이 경우 `harbor-values.yaml` 의 `storageClass` 를
`longhorn` 으로 바꾸세요.

---

## 5. MetalLB

베어메탈에는 로드밸런서가 없어서, MetalLB 없이는
`Service type=LoadBalancer` 가 영원히 `<pending>` 입니다.

```bash
helm repo add metallb https://metallb.github.io/metallb && helm repo update
helm install metallb metallb/metallb -n metallb-system --create-namespace

kubectl -n metallb-system rollout status deploy/metallb-controller

# 주소 범위를 실제 네트워크에 맞게 수정한 뒤 적용
kubectl apply -f harbor-k8s/manifests/metallb-pool.yaml
```

> **IP 풀은 공유기 DHCP 할당 범위 밖이어야 합니다.**
> 겹치면 IP 충돌로 간헐적으로 끊기는데, 원인 파악이 정말 어렵습니다.
> 공유기 설정에서 DHCP pool 을 먼저 확인하세요.

---

## 6. Ingress Controller

```bash
helm repo add ingress-nginx https://kubernetes.github.io/ingress-nginx && helm repo update

helm install ingress-nginx ingress-nginx/ingress-nginx \
  -n ingress-nginx --create-namespace \
  --set controller.service.type=LoadBalancer \
  --set controller.config.proxy-body-size=0

# EXTERNAL-IP 가 MetalLB 풀에서 할당되는지 확인
kubectl -n ingress-nginx get svc ingress-nginx-controller
```

`EXTERNAL-IP` 가 `<pending>` 이면 MetalLB 설정이 잘못된 것입니다.
여기서 나온 IP 를 이후 DNS 에 연결합니다.

> `proxy-body-size=0` 은 **필수**입니다. 기본값 1MB 로는 이미지 레이어 push 가
> `413 Request Entity Too Large` 로 실패합니다.

---

## 7. DNS

Harbor 호스트명이 위 EXTERNAL-IP 로 풀려야 합니다.

**간단히**: Harbor 를 쓰는 모든 장비(k8s 노드, Jenkins 에이전트, 개발 PC)의
`/etc/hosts` 에 추가.

```
192.168.56.200  harbor.anotherclass.lan
```

**제대로**: 공유기나 내부 DNS(dnsmasq, Pi-hole)에 A 레코드 등록.
장비가 늘어날수록 hosts 파일 관리는 금방 한계에 부딪힙니다.

---

## 8. cert-manager + 사내 CA

```bash
helm repo add jetstack https://charts.jetstack.io && helm repo update

helm install cert-manager jetstack/cert-manager \
  -n cert-manager --create-namespace \
  --set crds.enabled=true

kubectl -n cert-manager rollout status deploy/cert-manager-webhook

kubectl apply -f harbor-k8s/manifests/cert-manager-issuer.yaml

# Harbor 인증서 발급
kubectl create namespace harbor
kubectl apply -f harbor-k8s/manifests/harbor-cert.yaml

# READY=True 확인 후 다음 단계로
kubectl -n harbor get certificate harbor-tls
```

**왜 HTTP + `insecure-registries` 로 안 가는가**: 그 방식은 Harbor 를 쓰는
모든 노드와 에이전트에 예외 설정을 넣고 docker 를 재시작해야 합니다.
장비가 늘 때마다 반복되고, k8s 가 이미지를 pull 할 때도 같은 문제가 생깁니다.
CA 를 한 번 만들어 배포하는 편이 결국 더 단순하고, 갱신도 자동화됩니다.

---

## 9. Harbor 설치

```bash
helm repo add harbor https://helm.goharbor.io && helm repo update
helm search repo harbor/harbor --versions | head -5

# values 파일의 TODO 항목(호스트명, 비밀번호, storageClass)을 먼저 수정할 것
helm upgrade --install harbor harbor/harbor \
  -n harbor --create-namespace \
  -f harbor-k8s/values/harbor-values.yaml

kubectl -n harbor get pods -w
kubectl -n harbor get pvc      # 전부 Bound 여야 정상
```

전부 `Running` 이 되면 `https://harbor.anotherclass.lan` 접속.
기본 계정은 `admin` / values 에 지정한 비밀번호입니다.

---

## 10. CA 를 클라이언트에 배포

이 단계를 건너뛰면 `x509: certificate signed by unknown authority` 가 납니다.

CA 인증서를 꺼냅니다.

```bash
kubectl -n cert-manager get secret internal-ca-secret \
  -o jsonpath='{.data.tls\.crt}' | base64 -d > internal-ca.crt
```

### Jenkins 에이전트 (docker)

```bash
sudo mkdir -p /etc/docker/certs.d/harbor.anotherclass.lan
sudo cp internal-ca.crt /etc/docker/certs.d/harbor.anotherclass.lan/ca.crt
sudo systemctl restart docker
```

### k8s 노드 (containerd) — 모든 노드에서

```bash
sudo cp internal-ca.crt /usr/local/share/ca-certificates/internal-ca.crt
sudo update-ca-certificates
sudo systemctl restart containerd
```

시스템 신뢰 저장소에 넣는 방식이 containerd 버전(1.x / 2.x)에 무관하게 동작해서
`certs.d` 설정보다 안전합니다.

### 확인

```bash
docker login harbor.anotherclass.lan -u admin
```

---

## 11. 프로젝트와 로봇 계정

UI 에서 설정합니다. CI 에 개인 계정을 쓰지 마세요.

1. **Projects → New Project** → `aesa` 생성 (Private)
2. **Configuration → Immutable tags** → `**` 규칙 추가
   → 이미지 태그 덮어쓰기 방지. SAST 결과 재현성의 전제입니다.
3. **Robot Accounts → New Robot Account**
   - `ci-push` : push + pull  → Jenkins 용
   - `k8s-pull` : pull 만      → 배포 노드용

Jenkins 에 로봇 계정 토큰을 Credentials 로 등록합니다
(ID: `docker-registry-cred`, Username with password).

k8s 배포용 imagePullSecret:

```bash
kubectl create secret docker-registry harbor-pull \
  --docker-server=harbor.anotherclass.lan \
  --docker-username='robot$aesa+k8s-pull' \
  --docker-password='<TOKEN>' \
  -n <배포-네임스페이스>
```

---

## 12. 파이프라인 연동

`sast-pipeline/Jenkinsfile` 을 수정합니다.

```groovy
REGISTRY     = 'harbor.anotherclass.lan'
BUILD_IMAGE  = "${REGISTRY}/aesa/build:1.0.0"
STATIC_IMAGE = "${REGISTRY}/aesa/static:4.9"
```

기존 이미지를 옮길 때는 `skopeo` 나 `crane` 이 편합니다.

```bash
skopeo copy --dest-creds 'robot$aesa+ci-push:<TOKEN>' \
  docker://192.168.56.105:5000/aesa-build:1.0.0 \
  docker://harbor.anotherclass.lan/aesa/build:1.0.0
```

에이전트에서 `insecure-registries` 설정은 이제 제거해도 됩니다.

---

## 13. 운영

### 보존 정책과 GC — 처음에 같이 설정하세요

**태그를 지워도 디스크는 줄어들지 않습니다.** blob 은 GC 를 돌려야 사라집니다.
이걸 안 걸면 몇 달 안에 디스크가 찹니다.

- **Project → Policy → Tag Retention**: "최근 10개 유지" 등
- **Administration → Garbage Collection**: 주 1회 스케줄

### 백업

`resourcePolicy: keep` 때문에 `helm uninstall` 로는 PVC 가 지워지지 않지만,
디스크 장애는 별개입니다. 최소한 이 둘은 정기 백업하세요.

- PostgreSQL (`pg_dump`) — 프로젝트/계정/정책 메타데이터
- registry PVC — 이미지 실물

### 취약점 스캔

Trivy 가 켜져 있으므로 push 시 자동 스캔됩니다.
**Project → Configuration → Prevent vulnerable images from running**
으로 Critical 이상 pull 차단을 걸 수 있습니다.

이건 csbuild SAST 와 다른 계층입니다. SAST 는 직접 작성한 소스코드를,
Trivy 는 OS 패키지와 서드파티 의존성의 알려진 CVE 를 봅니다. 서로 대체 불가입니다.

### 프록시 캐시

**Registry → New Endpoint** 로 Docker Hub 를 등록하고 proxy cache 프로젝트를
만들면 Docker Hub rate limit 을 피하고, 외부망이 끊겨도 빌드가 돕니다.

---

## 트러블슈팅

| 증상 | 원인 | 조치 |
|---|---|---|
| 노드가 계속 `NotReady` | CNI 미설치 | 3단계 |
| `kubeadm init` 이 kubelet 대기에서 타임아웃 | cgroup 드라이버 불일치 | `SystemdCgroup = true` 확인 후 containerd 재시작 |
| PVC 가 `Pending` | StorageClass 없음/기본값 아님 | 4단계, `kubectl get sc` |
| Service EXTERNAL-IP 가 `<pending>` | MetalLB 미설치/풀 미설정 | 5단계 |
| push 시 `413 Request Entity Too Large` | ingress body size 제한 | `proxy-body-size: "0"` |
| `x509: certificate signed by unknown authority` | CA 미배포 | 10단계 |
| login 은 되는데 push 가 실패 | `externalURL` 과 ingress 호스트 불일치 | values 확인 |
| pod 간 통신 불가 / 간헐적 단절 | Pod CIDR 이 노드 대역과 충돌 | Pod CIDR 변경 (재설치 필요) |
| 이미지 pull 이 간헐적으로 실패 | MetalLB IP 가 DHCP 범위와 충돌 | 풀 범위 조정 |

### 처음부터 다시

```bash
sudo kubeadm reset -f
sudo rm -rf /etc/cni/net.d ~/.kube /var/lib/etcd
sudo iptables -F && sudo iptables -t nat -F && sudo iptables -t mangle -F && sudo iptables -X
sudo systemctl restart containerd
```
