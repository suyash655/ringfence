#!/usr/bin/env bash
# Hourly backup: a checked SQLite copy (scripts/backup_db.py: online backup API, integrity check,
# ledger hash chain), then the newest copy goes to S3. Needs the AWS CLI and an instance role (or
# Lightsail access key in ~/.aws) that may s3:PutObject on the bucket. Nothing is uploaded if the
# check fails.
#   crontab -e   ->   0 * * * * BUCKET=my-ringfence-backups /home/ubuntu/ringfence/deploy/aws/backup-to-s3.sh
set -euo pipefail
: "${BUCKET:?set BUCKET to your S3 bucket name}"
cd "$(dirname "$0")"

sudo docker compose exec -T ringfence python scripts/backup_db.py --dest /data/backups --keep 48
latest=$(sudo docker compose exec -T ringfence sh -c 'ls -1t /data/backups/*.db | head -1' | tr -d '\r')
tmp=$(mktemp)
sudo docker compose cp "ringfence:$latest" "$tmp"
aws s3 cp "$tmp" "s3://$BUCKET/ringfence/$(basename "$latest")" --only-show-errors
rm -f "$tmp"
echo "uploaded $(basename "$latest") to s3://$BUCKET/ringfence/"
