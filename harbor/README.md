# Ubuntu 24.04 + Kubernetes + Harbor 구축 가이드

Ubuntu 24.04 LTS 에 kubeadm 으로 쿠버네티스를 새로 설치하고, 그 위에 사설 컨테이너 레지스트리인 **Harbor** 를 Helm 으로 올리는 전체 절차입니다.
OS 설치 직후 상태에서 시작해서, 마지막에는 `docker push harbor.local:30003/...` 와 쿠버네티스 Pod 의 이미지 Pull 까지 동작하는 것을 목표로 합니다.

> 기준일: 2026-08 / 아래 버전은 그대로 붙여넣어도 동작하도록 고정(pin)해 두었습니다.
>
> 쿠버네티스 없이 **docker compose 로만** Harbor 를 띄우고 싶다면 [README-docker-compose.md](./README-docker-compose.md) 를 보세요. 그쪽이 Harbor 공식 표준 설치 방식이라 훨씬 간단합니다.

| 구성요소 | 버전 | 비고 |
|---|---|---|
| OS | Ubuntu 24.04 LTS (noble) | |
| 컨테이너 런타임 | containerd (docker apt 저장소의 `containerd.io`) | Docker Engine 아님 |
| Kubernetes | v1.35 | `pkgs.k8s.io` 저장소, v1.34/v1.36 도 동일 절차 |
| CNI | Calico v3.32.1 | tigera-operator 방식 |
| StorageClass | local-path-provisioner v0.0.37 | 단일 노드용 동적 프로비저너 |
| Helm | v3 최신 | |
| Harbor | Helm chart **1.19.2** (Harbor **2.15.2**) | NodePort + 자체서명 TLS |

## 0. 사전 준비

### 0-1. 하드웨어 / VM 사양

Harbor 는 core, portal, jobservice, registry, PostgreSQL, Redis, Trivy 까지 8개 내외의 Pod 가 뜹니다. 쿠버네티스 컨트롤플레인까지 같이 올리므로 여유 있게 잡으세요.

| 구분 | 최소 | 권장 |
|---|---|---|
| vCPU | 2 | 4 |
| RAM | 4 GB (Trivy 끄기) | 8 GB |
| Disk | 40 GB | 100 GB 이상 |

- 단일 노드(마스터 1대)로 진행합니다. 워커를 추가하려면 4단계 마지막의 `kubeadm join` 을 참고하세요.
- 이 문서는 노드 IP 를 `192.168.0.30`, Harbor 도메인을 `harbor.local` 로 가정합니다. **본인 환경 값으로 바꿔서 진행하세요.**

```bash
# 본인 노드 IP 확인
ip -4 addr show | grep inet
```

### 0-2. 이 문서에서 쓰는 변수

편의상 아래 값을 셸 변수로 잡아두고 진행하면 편합니다. (터미널을 새로 열면 다시 실행)

```bash
export NODE_IP=192.168.0.30
export HARBOR_DOMAIN=harbor.local
export HARBOR_PORT=30003
```

---

## 1. 노드 기본 설정 (OS)

```bash
# 1-1. 패키지 최신화 및 기본 도구 설치
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg apt-transport-https vim net-tools

# 1-2. 호스트명 지정
sudo hostnamectl set-hostname k8s-master

# 1-3. /etc/hosts 에 노드와 Harbor 도메인 등록
echo "${NODE_IP} k8s-master ${HARBOR_DOMAIN}" | sudo tee -a /etc/hosts
```

### 1-4. Swap 비활성화 (kubelet 필수 조건)

```bash
sudo swapoff -a
sudo sed -i '/[[:space:]]swap[[:space:]]/ s/^\(.*\)$/#\1/g' /etc/fstab

# Ubuntu 24.04 클라우드 이미지에는 swap.img 를 붙이는 systemd unit 이 있을 수 있음
sudo systemctl mask swap.target 2>/dev/null || true

# 확인 (아무것도 안 나와야 정상)
swapon --show
free -h
```

### 1-5. 커널 모듈 / 네트워크 파라미터

```bash
cat <<EOF | sudo tee /etc/modules-load.d/k8s.conf
overlay
br_netfilter
EOF

sudo modprobe overlay
sudo modprobe br_netfilter

cat <<EOF | sudo tee /etc/sysctl.d/k8s.conf
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF

sudo sysctl --system

# 확인 (셋 다 1)
sysctl net.bridge.bridge-nf-call-iptables net.ipv4.ip_forward
```

### 1-6. 방화벽

실습 환경이면 끄는 게 가장 간단합니다.

```bash
sudo systemctl disable --now ufw
```

방화벽을 유지해야 한다면 최소한 아래 포트를 열어야 합니다.

```bash
sudo ufw allow 6443/tcp          # kube-apiserver
sudo ufw allow 10250/tcp         # kubelet
sudo ufw allow 30000:32767/tcp   # NodePort (Harbor 30002/30003 포함)
sudo ufw allow 179/tcp           # Calico BGP (멀티 노드일 때)
```

---

## 2. containerd 설치

쿠버네티스 1.24 부터 Docker Engine 은 런타임으로 직접 쓰지 않습니다. containerd 만 설치합니다.

```bash
# 2-1. Docker 공식 apt 저장소 등록 (containerd.io 패키지를 받기 위함)
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | \
  sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu noble stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# 2-2. 설치
sudo apt-get update
sudo apt-get install -y containerd.io
```

### 2-3. containerd 설정 (SystemdCgroup + registry config_path)

Ubuntu 24.04 는 cgroup v2 이므로 **`SystemdCgroup = true` 가 필수**입니다. 이걸 빠뜨리면 kubelet 이 주기적으로 Pod 를 재시작하는 이상 증상이 납니다.

```bash
# 기본 설정 파일 생성
sudo mkdir -p /etc/containerd
containerd config default | sudo tee /etc/containerd/config.toml > /dev/null

# systemd cgroup 드라이버 사용
sudo sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml

sudo systemctl restart containerd
sudo systemctl enable containerd

# 확인
sudo containerd --version
grep -i systemdcgroup /etc/containerd/config.toml     # true 여야 함
grep -i config_path  /etc/containerd/config.toml      # 10단계에서 사용
```

`config_path` 가 비어 있다면(containerd 1.7 계열) 나중에 10단계에서 아래처럼 채워 넣습니다.

- containerd 2.x: `[plugins.'io.containerd.cri.v1.images'.registry]` 아래 `config_path = '/etc/containerd/certs.d'`
- containerd 1.7: `[plugins."io.containerd.grpc.v1.cri".registry]` 아래 `config_path = "/etc/containerd/certs.d"`

---

## 3. kubeadm / kubelet / kubectl 설치

```bash
KUBE_VERSION=v1.35

curl -fsSL https://pkgs.k8s.io/core:/stable:/${KUBE_VERSION}/deb/Release.key | \
  sudo gpg --dearmor -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg

echo "deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] \
https://pkgs.k8s.io/core:/stable:/${KUBE_VERSION}/deb/ /" | \
  sudo tee /etc/apt/sources.list.d/kubernetes.list > /dev/null

sudo apt-get update
sudo apt-get install -y kubelet kubeadm kubectl

# 자동 업그레이드로 버전이 틀어지는 것 방지
sudo apt-mark hold kubelet kubeadm kubectl
sudo systemctl enable kubelet

# 확인
kubeadm version
kubectl version --client
```

> 예전 `apt.kubernetes.io / kubernetes-xenial` 저장소는 폐쇄되었습니다. 반드시 `pkgs.k8s.io` 를 쓰세요.

---

## 4. 쿠버네티스 클러스터 생성

### 4-1. 이미지 미리 받기 (선택, 첫 init 시간 단축)

```bash
sudo kubeadm config images pull
```

### 4-2. 컨트롤플레인 초기화

```bash
sudo kubeadm init \
  --apiserver-advertise-address=${NODE_IP} \
  --pod-network-cidr=192.168.0.0/16 \
  --cri-socket=unix:///run/containerd/containerd.sock
```

> `--pod-network-cidr` 은 Calico 기본값(`192.168.0.0/16`)입니다. 노드 대역이 `192.168.0.x` 와 겹치면 반드시 다른 대역(예: `10.244.0.0/16`)으로 바꾸고, 6단계 Calico Installation 의 `cidr` 도 같이 바꿔야 합니다.

성공하면 마지막에 `kubeadm join ...` 명령이 출력됩니다. **워커 노드를 추가할 예정이면 이 줄을 복사해 두세요.** (분실 시 `kubeadm token create --print-join-command` 로 재발급)

### 4-3. kubectl 사용 설정

```bash
mkdir -p $HOME/.kube
sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config
sudo chown $(id -u):$(id -g) $HOME/.kube/config

kubectl get nodes     # 아직 NotReady (CNI 미설치)
```

### 4-4. CNI (Calico) 설치

```bash
kubectl create -f https://raw.githubusercontent.com/projectcalico/calico/v3.32.1/manifests/tigera-operator.yaml

cat <<EOF | kubectl apply -f -
apiVersion: operator.tigera.io/v1
kind: Installation
metadata:
  name: default
spec:
  calicoNetwork:
    ipPools:
      - blockSize: 26
        cidr: 192.168.0.0/16
        encapsulation: VXLANCrossSubnet
        natOutgoing: Enabled
        nodeSelector: all()
---
apiVersion: operator.tigera.io/v1
kind: APIServer
metadata:
  name: default
spec: {}
EOF

# 모든 Pod 가 Running 될 때까지 대기 (2~5분)
watch kubectl get pods -A
```

### 4-5. 단일 노드로 쓸 경우 taint 제거

컨트롤플레인 노드에도 Harbor Pod 가 뜨도록 taint 를 제거합니다.

```bash
kubectl taint nodes --all node-role.kubernetes.io/control-plane-

kubectl get nodes -o wide      # STATUS 가 Ready 여야 함
```

### 4-6. (선택) 워커 노드 추가

워커에서도 **1~3 단계를 동일하게 수행**한 뒤, 마스터에서 받은 join 명령을 실행합니다.

```bash
sudo kubeadm join 192.168.0.30:6443 --token <토큰> \
  --discovery-token-ca-cert-hash sha256:<해시>
```

---

## 5. StorageClass 준비 (local-path-provisioner)

Harbor 는 registry / database / redis / jobservice / trivy 용 PVC 를 5개 만듭니다. 동적 프로비저닝이 없으면 전부 `Pending` 으로 멈추므로 기본 StorageClass 를 먼저 준비합니다.

```bash
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.37/deploy/local-path-storage.yaml

# 기본 StorageClass 로 지정
kubectl patch storageclass local-path \
  -p '{"metadata": {"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'

# 확인 - local-path (default) 로 표시되어야 함
kubectl get sc
kubectl -n local-path-storage get pods
```

> 데이터는 노드의 `/opt/local-path-provisioner` 아래에 저장됩니다. 노드가 여러 대면 Pod 가 다른 노드로 옮겨갔을 때 데이터를 못 찾으니, 운영에서는 NFS/Ceph/클라우드 스토리지를 쓰세요.

---

## 6. Helm 설치

```bash
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
helm version
```

---

## 7. TLS 인증서 준비 (자체서명 CA)

Harbor 는 사실상 HTTPS 가 필수입니다(HTTP 로 쓰면 docker/containerd 에 insecure-registry 설정을 따로 해야 하고, 웹 UI 로그인도 불편합니다). 여기서는 자체 CA 를 만들어 서버 인증서를 발급합니다.

> Harbor 차트의 `certSource: auto` 를 쓰면 인증서를 자동 생성해 주지만, **`helm upgrade` 할 때마다 CA 가 새로 만들어져** 노드에 등록해 둔 CA 가 무효화됩니다. 그래서 직접 만들어 Secret 으로 넣는 방식을 권장합니다.

```bash
mkdir -p ~/harbor-certs && cd ~/harbor-certs

# 7-1. CA 키/인증서 (10년)
openssl genrsa -out ca.key 4096
openssl req -x509 -new -nodes -sha512 -days 3650 \
  -key ca.key -out ca.crt \
  -subj "/C=KR/ST=Seoul/L=Seoul/O=anotherclass/OU=devops/CN=harbor-ca"

# 7-2. 서버 키 / CSR
openssl genrsa -out harbor.key 4096
openssl req -sha512 -new \
  -key harbor.key -out harbor.csr \
  -subj "/C=KR/ST=Seoul/L=Seoul/O=anotherclass/OU=devops/CN=${HARBOR_DOMAIN}"

# 7-3. SAN 확장 (도메인 + IP 둘 다 넣어두면 편함)
cat > v3.ext <<EOF
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage=digitalSignature,nonRepudiation,keyEncipherment,dataEncipherment
extendedKeyUsage=serverAuth
subjectAltName=@alt_names

[alt_names]
DNS.1=${HARBOR_DOMAIN}
IP.1=${NODE_IP}
EOF

# 7-4. 서버 인증서 발급
openssl x509 -req -sha512 -days 3650 \
  -extfile v3.ext \
  -CA ca.crt -CAkey ca.key -CAcreateserial \
  -in harbor.csr -out harbor.crt

# 7-5. 확인 (SAN 에 harbor.local 이 보여야 함)
openssl x509 -in harbor.crt -noout -text | grep -A1 "Subject Alternative Name"
```

### 7-6. 인증서를 쿠버네티스 Secret 으로 등록

```bash
kubectl create namespace harbor

kubectl -n harbor create secret generic harbor-tls \
  --from-file=tls.crt=harbor.crt \
  --from-file=tls.key=harbor.key \
  --from-file=ca.crt=ca.crt

kubectl -n harbor get secret harbor-tls
```

---

## 8. Harbor 설치

### 8-1. Helm 저장소 등록

```bash
helm repo add harbor https://helm.goharbor.io
helm repo update
helm search repo harbor/harbor --versions | head
```

### 8-2. values.yaml 준비

이 저장소의 [`harbor/values.yaml`](./values.yaml) 을 그대로 쓰거나 아래처럼 직접 만듭니다.
`externalURL`, `nodePort`, `storageClass`, `secretKey` 만 본인 환경에 맞추면 됩니다.

```bash
cd ~/harbor-certs
cat > values.yaml <<EOF
expose:
  type: nodePort
  tls:
    enabled: true
    certSource: secret
    secret:
      secretName: harbor-tls
  nodePort:
    name: harbor
    ports:
      http:
        port: 80
        nodePort: 30002
      https:
        port: 443
        nodePort: 30003

externalURL: https://${HARBOR_DOMAIN}:${HARBOR_PORT}

harborAdminPassword: "Harbor12345"
secretKey: "aB3dEf6hIj9lMn2p"      # 반드시 16자리

persistence:
  enabled: true
  resourcePolicy: "keep"
  persistentVolumeClaim:
    registry:
      storageClass: "local-path"
      size: 50Gi
    jobservice:
      jobLog:
        storageClass: "local-path"
        size: 2Gi
    database:
      storageClass: "local-path"
      size: 10Gi
    redis:
      storageClass: "local-path"
      size: 2Gi
    trivy:
      storageClass: "local-path"
      size: 10Gi
  imageChartStorage:
    type: filesystem
    filesystem:
      rootdirectory: /storage

database:
  type: internal
redis:
  type: internal

trivy:
  enabled: true
EOF
```

> 메모리가 4GB 이하라면 `trivy.enabled: false` 로 두세요. Trivy 가 취약점 DB 를 올릴 때 메모리를 많이 씁니다.

### 8-3. 설치

```bash
helm upgrade --install harbor harbor/harbor \
  --namespace harbor --create-namespace \
  --version 1.19.2 \
  -f values.yaml

# 진행 상황 확인 (전부 Running / READY 될 때까지 3~10분)
kubectl -n harbor get pods -w
kubectl -n harbor get pvc
kubectl -n harbor get svc
```

정상이면 아래와 비슷하게 나옵니다.

```
NAME                                READY   STATUS    RESTARTS   AGE
harbor-core-...                     1/1     Running   0          5m
harbor-database-0                   1/1     Running   0          5m
harbor-jobservice-...               1/1     Running   0          5m
harbor-nginx-...                    1/1     Running   0          5m
harbor-portal-...                   1/1     Running   0          5m
harbor-redis-0                      1/1     Running   0          5m
harbor-registry-...                 2/2     Running   0          5m
harbor-trivy-0                      1/1     Running   0          5m
```

---

## 9. 접속 확인

### 9-1. 접속 PC(윈도우/맥)의 hosts 파일에 도메인 등록

- Windows: `C:\Windows\System32\drivers\etc\hosts` (관리자 권한 메모장)
- macOS/Linux: `/etc/hosts`

```
192.168.0.30  harbor.local
```

### 9-2. 브라우저 접속

```
https://harbor.local:30003
```

- ID: `admin` / PW: `Harbor12345` (values 의 `harborAdminPassword`)
- 자체서명 인증서라 경고가 뜹니다. `고급 > 계속 진행` 을 누르거나, 아래 9-3 처럼 CA 를 신뢰 목록에 넣으면 경고가 사라집니다.
- **로그인 후 비밀번호부터 변경하세요.**

### 9-3. 서버에서 CLI 로 확인

```bash
curl -I --cacert ~/harbor-certs/ca.crt https://${HARBOR_DOMAIN}:${HARBOR_PORT}/api/v2.0/systeminfo
curl -k https://${HARBOR_DOMAIN}:${HARBOR_PORT}/api/v2.0/systeminfo | head
```

---

## 10. 노드에 CA 신뢰 등록 (중요)

이 단계를 건너뛰면 `x509: certificate signed by unknown authority` 로 push/pull 이 전부 실패합니다.

### 10-1. OS 신뢰 저장소에 등록 (containerd 에 가장 간단하게 적용됨)

```bash
sudo cp ~/harbor-certs/ca.crt /usr/local/share/ca-certificates/harbor-ca.crt
sudo update-ca-certificates
sudo systemctl restart containerd
```

**클러스터의 모든 노드에서** 이 작업을 해야 합니다(워커가 있다면 ca.crt 를 복사해서 동일하게 수행).

### 10-2. (대안) containerd registry 별 설정

특정 레지스트리에만 적용하고 싶을 때 쓰는 방식입니다. 디렉터리 이름에 **포트까지** 포함해야 합니다.

```bash
sudo mkdir -p /etc/containerd/certs.d/${HARBOR_DOMAIN}:${HARBOR_PORT}
sudo cp ~/harbor-certs/ca.crt /etc/containerd/certs.d/${HARBOR_DOMAIN}:${HARBOR_PORT}/ca.crt

cat <<EOF | sudo tee /etc/containerd/certs.d/${HARBOR_DOMAIN}:${HARBOR_PORT}/hosts.toml
server = "https://${HARBOR_DOMAIN}:${HARBOR_PORT}"

[host."https://${HARBOR_DOMAIN}:${HARBOR_PORT}"]
  capabilities = ["pull", "resolve", "push"]
  ca = "/etc/containerd/certs.d/${HARBOR_DOMAIN}:${HARBOR_PORT}/ca.crt"
EOF

sudo systemctl restart containerd
```

이 방식은 `/etc/containerd/config.toml` 에 `config_path = "/etc/containerd/certs.d"` 가 설정되어 있어야 동작합니다(2-3 단계 참고).

### 10-3. Docker 를 쓸 경우

```bash
sudo mkdir -p /etc/docker/certs.d/${HARBOR_DOMAIN}:${HARBOR_PORT}
sudo cp ~/harbor-certs/ca.crt /etc/docker/certs.d/${HARBOR_DOMAIN}:${HARBOR_PORT}/ca.crt
sudo systemctl restart docker
```

---

## 11. 이미지 push / pull 테스트

테스트용으로 Docker CLI 를 설치합니다. (kubelet 은 containerd 를 쓰므로 서로 간섭하지 않습니다)

```bash
sudo apt-get install -y docker-ce docker-ce-cli docker-buildx-plugin
sudo usermod -aG docker $USER && newgrp docker
```

### 11-1. 프로젝트 생성

웹 UI 에서 `Projects > NEW PROJECT` 로 `anotherclass` 프로젝트를 만듭니다. (기본 제공되는 `library` 프로젝트를 그대로 써도 됩니다)

### 11-2. push

```bash
docker login ${HARBOR_DOMAIN}:${HARBOR_PORT} -u admin -p 'Harbor12345'

docker pull nginx:1.27-alpine
docker tag  nginx:1.27-alpine ${HARBOR_DOMAIN}:${HARBOR_PORT}/anotherclass/nginx:1.27-alpine
docker push ${HARBOR_DOMAIN}:${HARBOR_PORT}/anotherclass/nginx:1.27-alpine
```

### 11-3. pull 확인

```bash
docker rmi ${HARBOR_DOMAIN}:${HARBOR_PORT}/anotherclass/nginx:1.27-alpine
docker pull ${HARBOR_DOMAIN}:${HARBOR_PORT}/anotherclass/nginx:1.27-alpine

# containerd(크리) 쪽에서도 되는지 확인
sudo crictl pull ${HARBOR_DOMAIN}:${HARBOR_PORT}/anotherclass/nginx:1.27-alpine
```

웹 UI 의 프로젝트 > Repositories 에 이미지가 보이면 성공입니다.

---

## 12. 쿠버네티스에서 Harbor 이미지 사용하기

### 12-1. imagePullSecret 생성

```bash
kubectl create namespace anotherclass-221 2>/dev/null

kubectl -n anotherclass-221 create secret docker-registry harbor-cred \
  --docker-server=${HARBOR_DOMAIN}:${HARBOR_PORT} \
  --docker-username=admin \
  --docker-password='Harbor12345'
```

> Harbor 에서 프로젝트 전용 **로봇 계정(Robot Account)** 을 만들어 쓰는 것이 admin 계정보다 안전합니다. `Projects > 프로젝트 > Robot Accounts > NEW ROBOT ACCOUNT`.

### 12-2. Deployment 에 적용

이 저장소의 실습 매니페스트(예: `2214/deploy/k8s/blue/deployment.yaml`)를 Harbor 이미지로 바꾸려면 `spec.template.spec` 에 두 줄만 추가/수정합니다.

```yaml
    spec:
      imagePullSecrets:              # 추가
        - name: harbor-cred
      containers:
        - name: api-tester-2214
          image: harbor.local:30003/anotherclass/api-tester:v1.0.0   # 수정
          imagePullPolicy: Always
```

```bash
kubectl apply -f 2214/deploy/k8s/blue/deployment.yaml
kubectl -n anotherclass-221 get pods -w
kubectl -n anotherclass-221 describe pod <pod명> | grep -A5 Events   # Pull 성공 여부 확인
```

### 12-3. Jenkins 파이프라인 연동

이 저장소의 `2212/Jenkinsfile` 은 DockerHub 로 push 하도록 되어 있습니다. Harbor 로 바꾸려면 다음과 같이 수정합니다.

```groovy
environment {
    HARBOR_URL     = 'harbor.local:30003'
    HARBOR_PROJECT = 'anotherclass'
    CLASS_NUM      = '2212'
}

stage('컨테이너 빌드') {
    steps {
        sh "cp ./build/libs/app-0.0.1-SNAPSHOT.jar ./${CLASS_NUM}/build/docker/app-0.0.1-SNAPSHOT.jar"
        sh "docker build -t ${HARBOR_URL}/${HARBOR_PROJECT}/api-tester:v1.0.0 ./${CLASS_NUM}/build/docker"
    }
}

stage('컨테이너 업로드') {
    steps {
        // Jenkins > Credentials 에 'harbor-cred' 로 Username/Password 등록
        withCredentials([usernamePassword(credentialsId: 'harbor-cred',
                                          usernameVariable: 'HARBOR_USER',
                                          passwordVariable: 'HARBOR_PASS')]) {
            sh "echo \$HARBOR_PASS | docker login ${HARBOR_URL} -u \$HARBOR_USER --password-stdin"
            sh "docker push ${HARBOR_URL}/${HARBOR_PROJECT}/api-tester:v1.0.0"
        }
    }
}
```

Jenkins 가 도는 서버에도 **10단계의 CA 등록**과 `/etc/hosts` 등록이 필요합니다.

---

## 13. 운영

### 설정 변경 / 업그레이드

```bash
# values 수정 후
helm upgrade harbor harbor/harbor -n harbor --version 1.19.2 -f values.yaml

# 차트 버전 업그레이드
helm repo update
helm search repo harbor/harbor --versions | head
helm upgrade harbor harbor/harbor -n harbor --version <새버전> -f values.yaml
```

### 삭제 / 재설치

```bash
helm uninstall harbor -n harbor

# PVC 는 resourcePolicy: keep 때문에 남아 있음 → 데이터까지 지우려면
kubectl -n harbor delete pvc --all
kubectl delete ns harbor
```

### 백업 포인트

- PostgreSQL 데이터: `harbor-database-0` PVC (`pg_dump` 권장)
- 이미지 실데이터: `harbor-registry` PVC (노드의 `/opt/local-path-provisioner/...`)
- 자체 CA/인증서: `~/harbor-certs` 디렉터리 (분실하면 클라이언트 신뢰 설정을 전부 다시 해야 함)

---

## 14. 트러블슈팅

| 증상 | 원인 / 해결 |
|---|---|
| `kubectl get nodes` 가 NotReady | CNI 미설치. 4-4 단계 Calico 설치 및 `kubectl get pods -n calico-system` 확인 |
| kubelet 이 계속 재시작 | cgroup 드라이버 불일치. 2-3 단계 `SystemdCgroup = true` 확인 후 `systemctl restart containerd kubelet` |
| `kubeadm init` 실패: swap | `swapoff -a` 후 `/etc/fstab` 주석 처리 (1-4) |
| Harbor Pod 가 `Pending`, PVC 도 `Pending` | 기본 StorageClass 없음. 5단계 수행 후 `kubectl get sc` 확인 |
| `harbor-core` CrashLoopBackOff | `kubectl -n harbor logs deploy/harbor-core`. 대부분 `externalURL` 오타 또는 DB Pod 미기동 |
| `x509: certificate signed by unknown authority` | 10단계 CA 등록 누락. **push 하는 서버 / Pod 를 띄우는 모든 노드** 에 등록 필요 |
| `x509: cannot validate certificate for 192.168.0.30 because it doesn't contain any IP SANs` | IP 로 접속 중인데 인증서 SAN 에 IP 가 없음. 7-3 의 `IP.1` 추가 후 인증서 재발급 |
| `docker login` 시 `connection refused` | NodePort 확인: `kubectl -n harbor get svc harbor`. 방화벽 30000-32767 개방 확인 |
| push 시 `413 Request Entity Too Large` | 대용량 레이어. NodePort 방식에선 잘 안 나지만, Ingress 사용 시 `nginx.ingress.kubernetes.io/proxy-body-size: "0"` 필요 |
| `unauthorized: unauthorized to access repository` | 프로젝트가 없거나 권한 없음. Harbor UI 에서 프로젝트 생성 / 멤버 권한 확인 |
| helm upgrade 후 갑자기 인증서 오류 | `certSource: auto` 를 쓰고 있음. 7단계 방식(`certSource: secret`)으로 전환 |
| Trivy Pod OOMKilled | 메모리 부족. `trivy.enabled: false` 또는 노드 메모리 증설 |

### 로그 확인 명령 모음

```bash
kubectl -n harbor get pods
kubectl -n harbor logs deploy/harbor-core --tail=100
kubectl -n harbor logs deploy/harbor-nginx --tail=100
kubectl -n harbor logs deploy/harbor-registry -c registry --tail=100
kubectl -n harbor describe pod <pod명>

# 노드 쪽
sudo journalctl -u kubelet -f
sudo journalctl -u containerd -f
sudo crictl images
```

---

## 부록 A. 도메인 없이 노드 IP 로만 쓰기

`/etc/hosts` 수정이 번거로우면 도메인 대신 IP 를 그대로 씁니다.

```bash
export HARBOR_DOMAIN=192.168.0.30
```

- 7-2 의 CN 을 IP 로, 7-3 의 SAN 에 `IP.1` 을 반드시 넣습니다.
- `externalURL: https://192.168.0.30:30003`
- 이미지 태그: `192.168.0.30:30003/anotherclass/nginx:1.27-alpine`

## 부록 B. 포트 없이 `https://harbor.local` 로 접속하기

NodePort 라 URL 에 `:30003` 이 붙는 게 싫다면 두 가지 선택지가 있습니다.

**B-1. MetalLB (권장)** — 베어메탈에서 LoadBalancer 타입을 쓰게 해 줍니다.

```bash
helm repo add metallb https://metallb.github.io/metallb
helm upgrade --install metallb metallb/metallb -n metallb-system --create-namespace

cat <<EOF | kubectl apply -f -
apiVersion: metallb.io/v1beta1
kind: IPAddressPool
metadata:
  name: default-pool
  namespace: metallb-system
spec:
  addresses:
    - 192.168.0.240-192.168.0.250      # 노드와 같은 대역의 미사용 IP
---
apiVersion: metallb.io/v1beta2
kind: L2Advertisement
metadata:
  name: default
  namespace: metallb-system
spec:
  ipAddressPools:
    - default-pool
EOF
```

values.yaml 을 아래처럼 바꾸고 `helm upgrade` 합니다.

```yaml
expose:
  type: loadBalancer
  tls:
    enabled: true
    certSource: secret
    secret:
      secretName: harbor-tls
  loadBalancer:
    name: harbor
    IP: "192.168.0.240"
    ports:
      httpPort: 80
      httpsPort: 443
externalURL: https://harbor.local
```

`/etc/hosts` 는 `192.168.0.240  harbor.local` 로 바꾸고, 이미지 태그에서 포트를 뺍니다.

**B-2. Ingress Controller** — Harbor 차트는 `expose.type: ingress` 도 지원합니다.
다만 **ingress-nginx 는 2026년 3월 EOL(보안 패치 포함 중단)** 이므로 새로 구축하는 환경에서는 권장하지 않습니다. Ingress 를 꼭 쓰려면 Traefik 등 유지보수 중인 컨트롤러를 쓰거나, Gateway API(차트의 `expose.type: route`)로 가세요.

## 부록 C. 운영 환경으로 갈 때 바꿔야 할 것

| 항목 | 실습(이 문서) | 운영 권장 |
|---|---|---|
| 인증서 | 자체서명 CA | 공인 인증서 또는 cert-manager + Let's Encrypt |
| DB / Redis | 차트 내장 (`type: internal`) | 외부 PostgreSQL / Redis (`type: external`) |
| 이미지 저장소 | local-path (노드 로컬 디스크) | S3 / OSS / NFS 등 (`imageChartStorage.type: s3`) |
| admin 비밀번호 | values 평문 | `existingSecretAdminPassword` 로 Secret 참조 |
| `secretKey` | 문서의 예시값 | 16자리 랜덤값을 Secret 으로 주입 |
| 접근 계정 | admin | 프로젝트별 Robot Account + OIDC/LDAP 연동 |
| 노드 | 단일 노드 | 컨트롤플레인 3대 + 워커 |

## 부록 D. 쿠버네티스 설치 되돌리기 (제거)

설치를 중단했거나 compose 방식([README-docker-compose.md](./README-docker-compose.md))으로 갈아탈 때, 노드를 설치 전 상태로 되돌리는 절차입니다.
`apt-get update` 에서 `pkgs.k8s.io` 를 못 받아 오는 에러도 이걸로 사라집니다.

```bash
# D-1. 클러스터 초기화 흔적 제거 (kubeadm init 을 실행한 적 있다면)
sudo kubeadm reset -f --cri-socket=unix:///run/containerd/containerd.sock || true

# D-2. 패키지 제거
sudo systemctl stop kubelet 2>/dev/null || true
sudo apt-mark unhold kubelet kubeadm kubectl 2>/dev/null || true
sudo apt-get purge -y kubeadm kubectl kubelet kubernetes-cni cri-tools
sudo apt-get autoremove -y

# D-3. apt 저장소 제거 ← apt-get update 에러의 직접 원인
sudo rm -f /etc/apt/sources.list.d/kubernetes.list
sudo rm -f /etc/apt/sources.list.d/kubernetes.sources
sudo rm -f /etc/apt/keyrings/kubernetes-apt-keyring.gpg

# 남아 있는 항목이 없는지 확인 (출력이 없어야 정상)
grep -rn "kubernetes\|pkgs.k8s.io" /etc/apt/sources.list /etc/apt/sources.list.d/ 2>/dev/null

# D-4. 캐시 정리 후 확인
sudo rm -rf /var/lib/apt/lists/*
sudo apt-get update          # 에러 없이 끝나야 함

# D-5. 설정/데이터 잔재 삭제
sudo rm -rf /etc/kubernetes /var/lib/etcd /var/lib/kubelet \
            /etc/cni/net.d /var/lib/cni /opt/cni /var/run/kubernetes
rm -rf $HOME/.kube

# D-6. CNI 가 만든 가상 인터페이스 제거 (Calico/Flannel 설치까지 갔다면)
for i in cni0 flannel.1 vxlan.calico tunl0 kube-ipvs0; do
  sudo ip link delete $i 2>/dev/null || true
done

# D-7. 1단계에서 넣은 커널 설정 되돌리기 (선택)
sudo rm -f /etc/modules-load.d/k8s.conf /etc/sysctl.d/k8s.conf
sudo sysctl --system
# swap 을 다시 쓰려면
sudo systemctl unmask swap.target
sudo sed -i '/[[:space:]]swap[[:space:]]/ s/^#//' /etc/fstab
sudo swapon -a
```

**주의사항**

- `containerd.io` 는 **지우지 마세요.** Docker Engine 이 이 패키지에 의존하므로, 제거하면 compose 방식 Harbor 까지 같이 죽습니다.
- `net.ipv4.ip_forward = 1` 은 Docker 도 사용합니다. D-7 을 실행했다면 Docker 컨테이너의 외부 통신이 되는지 확인하세요.
- iptables 규칙을 강제로 비우는 명령(`iptables -F` 등)은 **Docker 의 NAT 규칙까지 지웁니다.** 꼭 필요하면 실행 후 `sudo systemctl restart docker` 로 복구하세요. 보통은 D-1 의 `kubeadm reset` 만으로 충분합니다.

**확인**

```bash
sudo apt-get update            # kubernetes 관련 에러 없음
which kubeadm kubelet kubectl  # 아무것도 출력되지 않음
docker ps                      # Docker 는 정상 동작
```

---

## 전체 순서 요약 (체크리스트)

```
[ ] 1. swap off / 커널모듈 / sysctl / hosts / 방화벽
[ ] 2. containerd 설치 + SystemdCgroup=true
[ ] 3. kubeadm, kubelet, kubectl 설치 (pkgs.k8s.io)
[ ] 4. kubeadm init → kubeconfig → Calico → taint 제거
[ ] 5. local-path-provisioner 설치 + default SC 지정
[ ] 6. Helm 설치
[ ] 7. openssl 로 CA/서버 인증서 생성 → harbor-tls Secret 생성
[ ] 8. helm repo add harbor → values.yaml → helm upgrade --install
[ ] 9. 브라우저 https://harbor.local:30003 접속 (admin/Harbor12345)
[ ] 10. 모든 노드에 ca.crt 신뢰 등록 + containerd 재시작
[ ] 11. docker login / tag / push / pull 테스트
[ ] 12. imagePullSecret 만들고 Deployment 에 적용
```

## 참고 링크

- [Harbor 공식 문서](https://goharbor.io/docs/)
- [goharbor/harbor-helm 릴리즈](https://github.com/goharbor/harbor-helm/releases)
- [kubeadm 설치 가이드](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/install-kubeadm/)
- [Calico 온프레미스 설치](https://docs.tigera.io/calico/latest/getting-started/kubernetes/self-managed-onprem/onpremises)
- [local-path-provisioner](https://github.com/rancher/local-path-provisioner)
