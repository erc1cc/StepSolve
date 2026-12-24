#!/bin/bash
# First boot only: Docker, the Compose plugin, a swap file and the app directory.
# The app itself is started later by the Deploy workflow (deploy/deploy.sh over SSM).
set -euxo pipefail

dnf install -y docker
systemctl enable --now docker

# Compose plugin, pinned and checksummed (Amazon Linux doesn't package it).
COMPOSE_VERSION=v5.8.1
COMPOSE_SHA256=e169103deb35aa6633a78eca0a2a0658275d573dd689a33c839c71badfa00cce
mkdir -p /usr/local/lib/docker/cli-plugins
curl -fsSL -o /tmp/docker-compose \
  "https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-aarch64"
echo "${COMPOSE_SHA256}  /tmp/docker-compose" | sha256sum -c -
install -m 0755 /tmp/docker-compose /usr/local/lib/docker/cli-plugins/docker-compose

# 1 GiB of swap: a cushion for the t4g.micro's 1 GiB of RAM.
if [ ! -f /swapfile ]; then
  dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile
  echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi
swapon -a
sysctl -w vm.swappiness=10
echo 'vm.swappiness=10' >/etc/sysctl.d/90-stepsolve.conf

mkdir -p /opt/stepsolve
chmod 700 /opt/stepsolve
