#!/usr/bin/env bash
# =============================================================================
# 마스터 노드 초기화 (kubeadm init)
#
#   sudo NODE_IP=192.168.56.105 ./01-init-master.sh
# =============================================================================
set -euo pipefail

# 이 노드의 실제 IP. 반드시 명시한다.
# NIC 가 여러 개인 베어메탈에서 자동 선택에 맡기면 엉뚱한 인터페이스를 잡는다.
NODE_IP="${NODE_IP:?NODE_IP 를 지정하세요. 예: sudo NODE_IP=192.168.56.105 $0}"

# [중요] Pod CIDR 은 노드가 속한 대역과 절대 겹치면 안 된다.
# Calico 공식 매니페스트 기본값이 192.168.0.0/16 인데,
# 노드가 192.168.x.x 대역이면 그대로 쓰는 순간 통신이 깨진다.
POD_CIDR="${POD_CIDR:-10.244.0.0/16}"
SVC_CIDR="${SVC_CIDR:-10.96.0.0/12}"

log() { echo -e "\n\033[1;32m[$(date +%H:%M:%S)] $*\033[0m"; }

if [[ $EUID -ne 0 ]]; then
    echo "root 권한으로 실행하세요." >&2
    exit 1
fi

log "kubeadm init  (node=${NODE_IP}, pod=${POD_CIDR}, svc=${SVC_CIDR})"

# --control-plane-endpoint 를 지정해두면 나중에 마스터를 늘려 HA 로 갈 때
# 클러스터를 재구축하지 않아도 된다. 단일 노드여도 넣어두는 편이 낫다.
kubeadm init \
    --apiserver-advertise-address="${NODE_IP}" \
    --control-plane-endpoint="${NODE_IP}:6443" \
    --pod-network-cidr="${POD_CIDR}" \
    --service-cidr="${SVC_CIDR}" \
    --upload-certs

log "kubeconfig 배치"
TARGET_USER="${SUDO_USER:-root}"
TARGET_HOME=$(getent passwd "${TARGET_USER}" | cut -d: -f6)

mkdir -p "${TARGET_HOME}/.kube"
cp -f /etc/kubernetes/admin.conf "${TARGET_HOME}/.kube/config"
chown "$(id -u "${TARGET_USER}")":"$(id -g "${TARGET_USER}")" "${TARGET_HOME}/.kube/config"
chmod 600 "${TARGET_HOME}/.kube/config"

export KUBECONFIG=/etc/kubernetes/admin.conf

log "join 명령 (워커 노드에서 실행 / 24시간 후 만료)"
kubeadm token create --print-join-command | tee /root/kubeadm-join.txt
echo "  -> /root/kubeadm-join.txt 에 저장됨"
echo "  -> 만료 후 재발급: kubeadm token create --print-join-command"

cat <<EOF

$(log "다음 단계")
  1) CNI 설치 (아래 참고). 설치 전까지 노드는 NotReady 가 정상이다.
  2) 단일 노드로 쓸 경우 control-plane taint 제거:

       kubectl taint nodes --all node-role.kubernetes.io/control-plane-

  3) Calico 설치:

       kubectl create -f https://raw.githubusercontent.com/projectcalico/calico/<VERSION>/manifests/tigera-operator.yaml
       kubectl create -f harbor-k8s/manifests/calico-custom-resources.yaml

     <VERSION> 은 https://github.com/projectcalico/calico/releases 에서 확인.
     custom-resources.yaml 의 cidr 이 ${POD_CIDR} 인지 반드시 확인할 것.

  4) 확인:

       kubectl get nodes -w        # Ready 로 바뀔 때까지
       kubectl get pods -A

EOF
