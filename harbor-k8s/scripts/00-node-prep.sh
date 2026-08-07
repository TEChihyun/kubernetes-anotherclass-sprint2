#!/usr/bin/env bash
# =============================================================================
# k8s 노드 공통 준비 스크립트 (Ubuntu 22.04 / 24.04)
#
# 마스터/워커 모든 노드에서 동일하게 실행한다.
# 실행 후 마스터에서만 kubeadm init, 워커에서는 kubeadm join 을 수행한다.
#
#   sudo ./00-node-prep.sh
# =============================================================================
set -euo pipefail

# 설치할 쿠버네티스 마이너 버전.
# 지원 중인 버전인지 먼저 확인할 것: https://kubernetes.io/releases/
K8S_MINOR="${K8S_MINOR:-v1.33}"

log() { echo -e "\n\033[1;32m[$(date +%H:%M:%S)] $*\033[0m"; }

if [[ $EUID -ne 0 ]]; then
    echo "root 권한으로 실행하세요: sudo $0" >&2
    exit 1
fi

# -----------------------------------------------------------------------------
log "1/8  swap 비활성화"
# kubelet 은 기본적으로 swap 이 켜져 있으면 기동을 거부한다.
swapoff -a
# 재부팅 후 되살아나지 않도록 fstab 주석 처리
sed -i.bak '/[[:space:]]swap[[:space:]]/s/^\(.*\)$/#\1/g' /etc/fstab
# 클라우드 이미지가 systemd swap 유닛을 쓰는 경우
systemctl mask swap.target 2>/dev/null || true

# -----------------------------------------------------------------------------
log "2/8  시간 동기화 (chrony)"
# 베어메탈에서 가장 흔한 함정. 노드 간 시계가 틀어지면 TLS 인증서 검증과
# etcd 리더 선출이 깨진다. 증상이 엉뚱하게 나타나므로 원인 찾기가 어렵다.
apt-get update -qq
apt-get install -y -qq chrony
systemctl enable --now chrony
chronyc sources || true

# -----------------------------------------------------------------------------
log "3/8  커널 모듈 로드"
cat <<'EOF' >/etc/modules-load.d/k8s.conf
overlay
br_netfilter
EOF
modprobe overlay
modprobe br_netfilter

# -----------------------------------------------------------------------------
log "4/8  sysctl 설정"
cat <<'EOF' >/etc/sysctl.d/99-kubernetes.conf
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF
sysctl --system >/dev/null

# -----------------------------------------------------------------------------
log "5/8  containerd 설치"
apt-get install -y -qq ca-certificates curl gnupg
install -m 0755 -d /etc/apt/keyrings

if [[ ! -f /etc/apt/keyrings/docker.gpg ]]; then
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg |
        gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    chmod a+r /etc/apt/keyrings/docker.gpg
fi

cat <<EOF >/etc/apt/sources.list.d/docker.list
deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable
EOF

apt-get update -qq
apt-get install -y -qq containerd.io

# -----------------------------------------------------------------------------
log "6/8  containerd cgroup 드라이버를 systemd 로 변경"
# 이 설정을 빠뜨리면 kubeadm init 이 kubelet 대기 중 타임아웃으로 실패한다.
# Ubuntu 는 systemd cgroup 이므로 kubelet 과 반드시 일치시켜야 한다.
mkdir -p /etc/containerd
containerd config default >/etc/containerd/config.toml
sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml

# 사설 레지스트리 CA 를 신뢰시키기 위한 디렉토리 (Harbor 설치 후 사용)
mkdir -p /etc/containerd/certs.d

systemctl restart containerd
systemctl enable containerd

if ! grep -q 'SystemdCgroup = true' /etc/containerd/config.toml; then
    echo "경고: SystemdCgroup 설정을 확인하세요." >&2
fi

# -----------------------------------------------------------------------------
log "7/8  kubeadm / kubelet / kubectl 설치 (${K8S_MINOR})"
if [[ ! -f /etc/apt/keyrings/kubernetes-apt-keyring.gpg ]]; then
    curl -fsSL "https://pkgs.k8s.io/core:/stable:/${K8S_MINOR}/deb/Release.key" |
        gpg --dearmor -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
fi

cat <<EOF >/etc/apt/sources.list.d/kubernetes.list
deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] \
https://pkgs.k8s.io/core:/stable:/${K8S_MINOR}/deb/ /
EOF

apt-get update -qq
apt-get install -y -qq kubelet kubeadm kubectl
# 의도치 않은 자동 업그레이드로 클러스터가 깨지는 것을 막는다.
apt-mark hold kubelet kubeadm kubectl
systemctl enable kubelet

# -----------------------------------------------------------------------------
log "8/8  확인"
containerd --version
kubeadm version -o short
echo
echo "swap:  $(free -h | awk '/Swap/{print $2}')  (0B 여야 정상)"
echo
echo "완료. 다음 단계:"
echo "  마스터 -> harbor-k8s/scripts/01-init-master.sh"
echo "  워커   -> 마스터에서 출력된 kubeadm join 명령 실행"
