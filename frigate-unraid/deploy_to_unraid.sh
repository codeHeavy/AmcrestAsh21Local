#!/usr/bin/env bash
set -euo pipefail

UNRAID_IP="${1:-192.168.1.10}"
STACK_NAME="frigate"
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "==> Deploying Frigate + Amcrest PTZ Bridge to root@${UNRAID_IP}..."
ssh -i ~/.ssh/id_ed25519 "root@${UNRAID_IP}" "mkdir -p /mnt/user/appdata/frigate /mnt/user/appdata/frigate/config /mnt/user/data/frigate/media /mnt/user/appdata/frigate/ptz-bridge"
scp -i ~/.ssh/id_ed25519 -r "${SRC_DIR}/bridge" "${SRC_DIR}/frigate" "${SRC_DIR}/docker-compose.yml" "${SRC_DIR}/.env" "root@${UNRAID_IP}:/mnt/user/appdata/frigate/"

ssh -i ~/.ssh/id_ed25519 "root@${UNRAID_IP}" "
  set -e
  chmod 600 /mnt/user/appdata/frigate/.env
  cp /mnt/user/appdata/frigate/frigate/config.yml /mnt/user/appdata/frigate/config/config.yml

  # Register with Unraid Docker Compose Manager plugin if installed
  CM_DIR=/boot/config/plugins/compose.manager/projects/${STACK_NAME}
  if [ -d /boot/config/plugins/compose.manager/projects ]; then
    mkdir -p \"\${CM_DIR}\"
    printf '%s' '${STACK_NAME}' > \"\${CM_DIR}/name\"
    sed 's|build: ./bridge|build: /mnt/user/appdata/frigate/bridge|' /mnt/user/appdata/frigate/docker-compose.yml > \"\${CM_DIR}/docker-compose.yml\"
    cp /mnt/user/appdata/frigate/.env \"\${CM_DIR}/.env\"
    chmod 600 \"\${CM_DIR}/.env\"
    cd \"\${CM_DIR}\"
    echo '==> Registered stack in Unraid Docker Compose Manager: ${STACK_NAME}'
  else
    cd /mnt/user/appdata/frigate
  fi

  docker compose up -d --build
  docker compose ps
"

echo ""
echo "==> Done! Open Frigate at: http://${UNRAID_IP}:5000"
