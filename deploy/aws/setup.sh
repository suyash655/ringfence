#!/usr/bin/env bash
# One-time set-up of a fresh Ubuntu 24.04 server (Lightsail or EC2) for RingFence.
# Run as the default user (ubuntu):  bash setup.sh
# It installs Docker, clones the repository and builds the image. It does NOT write secrets:
# you fill in deploy/aws/.env yourself (docs/DEPLOY_AWS.md, step 4), then start it.
set -euo pipefail

REPO="${REPO:-https://github.com/suyash655/ringfence.git}"
DIR="${DIR:-$HOME/ringfence}"

echo "== Docker"
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

echo "== Swap (1 GB): the solver and the image build need more than 512 MB on the smallest plans"
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  echo "/swapfile none swap sw 0 0" | sudo tee -a /etc/fstab >/dev/null
fi

echo "== Code"
if [ -d "$DIR/.git" ]; then git -C "$DIR" pull --ff-only; else git clone "$REPO" "$DIR"; fi

cd "$DIR/deploy/aws"
if [ ! -f .env ]; then
  cp ../../.env.example .env
  chmod 600 .env
  echo
  echo "Now edit $DIR/deploy/aws/.env (RINGFENCE_DOMAIN and the four secrets), then run:"
  echo "  cd $DIR/deploy/aws && GIT_COMMIT=\$(git rev-parse HEAD) sudo -E docker compose up -d --build"
else
  echo "== Build and start"
  GIT_COMMIT=$(git rev-parse HEAD) sudo -E docker compose up -d --build
  sudo docker compose ps
fi
