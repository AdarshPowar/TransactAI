#!/bin/bash
# Runs only in the first-boot CloudFormation script on a new Amazon Linux 2023 instance.
set -euo pipefail
umask 077
cd /opt/transactai
test ! -e secrets
test ! -f .env
dnf install -y docker
systemctl enable --now docker
install -d -m 755 /usr/local/lib/docker/cli-plugins
plugin=/usr/local/lib/docker/cli-plugins/docker-compose
curl -fsSL --retry 4 --max-time 240 -o "$plugin" \
    https://github.com/docker/compose/releases/download/v2.39.2/docker-compose-linux-x86_64
echo "a55a8cd4ef103aac282812554e531aac8df7e914a287ee81e14d695556a22902  $plugin" | sha256sum -c -
chmod 0755 "$plugin"
docker compose version
docker load -i image.tar
docker image inspect transactai-aws-api:phase11 --format '{{.Architecture}}' | grep -qx amd64
token=$(curl -fsS --noproxy '*' -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token)
address=$(curl -fsS --noproxy '*' -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/local-ipv4)
[[ "$address" =~ ^10\.73\.1\.[0-9]{1,3}$ ]]
project="transactai-aws-$INSTALL_ID"
test -z "$(docker ps -aq --filter "label=com.docker.compose.project=$project")"
test -z "$(docker volume ls -q --filter "name=$project")"
python3 deploy/aws/stage.py
cat > .env <<EOF
COMPOSE_PROJECT_NAME=$project
COMPOSE_FILE=docker-compose.yml:deploy/aws/compose.yml
TRANSACTAI_IMAGE=transactai-aws-api:phase11
TRANSACTAI_PRIVATE_IP=$address
TRANSACTAI_SECRETS_DIR=/opt/transactai/secrets
EOF
docker compose config --quiet
docker compose up --no-build --wait --wait-timeout 300 gateway
curl -fsS --noproxy '*' --max-time 8 "http://$address:8080/ready" >/dev/null
