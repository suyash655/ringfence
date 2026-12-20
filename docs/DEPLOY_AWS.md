# Moving RingFence to AWS

RingFence is one Docker container with a SQLite database. On AWS the simplest setup that keeps
the data and gives real phones HTTPS is **one small server running Docker**, with **Caddy** in front
for the certificate. The files are in `deploy/aws/`. CI starts this exact stack on every push
(job `aws-stack`), so the files are tested, but no real AWS account was used to write this guide.

## Which AWS service

| Option | Keeps the database? | HTTPS | Cost (USD, Dec 2026 list prices, check) | Verdict |
|---|---|---|---|---|
| **Lightsail instance, 1 GB** + Docker + Caddy | Yes, on the server's disk | Caddy, automatic | about $7/month; new accounts often get a free first 3 months | **Recommended** |
| EC2 `t4g.small` / `t3.small` + Docker + Caddy | Yes (EBS disk) | Caddy, automatic | about $12-15/month; `t3.micro` is in the 12-month free tier but 1 GB is tight | Same files, more knobs |
| App Runner | **No**: the disk is wiped on every deploy and restart (like Render free) | Built in | from about $5/month plus usage | Only for a throwaway demo |
| ECS Fargate + EFS | Yes, but SQLite on a network file system risks locking errors | Needs a load balancer (about $16/month extra) | $30+/month | Not worth it for one container |

Why not Render's free plan for the field test: it sleeps after 15 idle minutes, has 0.1 CPU and
loses the database on every restart or deploy. A 1 GB Lightsail server has a full vCPU (burstable),
keeps the data, and never sleeps.

## Steps (Lightsail, about 20 minutes)

1. **Create the server.** Lightsail console > Create instance > Linux/Unix > **OS only: Ubuntu 24.04**
   > plan with **1 GB RAM** (or 2 GB). Pick the region nearest the testers (for Mozambique:
   `af-south-1` Cape Town if your account has it enabled, otherwise `eu-west-1` or `ap-south-1`).
2. **Give it a fixed address and open the ports.** Networking > Create static IP > attach it.
   Instance > Networking > IPv4 firewall: allow **HTTP 80** and **HTTPS 443** (SSH 22 is open already).
3. **Install.** Connect with the browser SSH button, then:
   ```sh
   curl -fsSL https://raw.githubusercontent.com/suyash655/ringfence/main/deploy/aws/setup.sh -o setup.sh
   bash setup.sh
   ```
   It installs Docker, adds 1 GB of swap, clones the repository and creates `deploy/aws/.env`
   from `.env.example`. Read `setup.sh` before running it.
4. **Fill in `~/ringfence/deploy/aws/.env`** (`nano ~/ringfence/deploy/aws/.env`):
   - `RINGFENCE_DOMAIN`: your domain, or with no domain the static IP through sslip.io, written
     with dashes or dots, e.g. `13.250.10.20.sslip.io`. If you use your own domain, first add a DNS
     `A` record pointing to the static IP.
   - `RINGFENCE_APPROVAL_SECRET`, `RINGFENCE_SESSION_SECRET`, `RINGFENCE_DEMO_PASSWORD`,
     `RINGFENCE_HASH_SALT`: new random values, at least 12 characters each:
     `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`. The server refuses to start
     with demo values (`RINGFENCE_PUBLIC_DEPLOY=1` is set by the compose file).
   - `RINGFENCE_SOLVER_WORKERS=1` on a 1 GB server (2 on 2 vCPUs).
   - Optional: `GEMINI_API_KEY` for the live model, `TELEGRAM_BOT_TOKEN`, Twilio values.
   - Leave `RINGFENCE_DB_PATH` empty: the compose file puts the database on the data volume.
5. **Start it:**
   ```sh
   cd ~/ringfence/deploy/aws && GIT_COMMIT=$(git rev-parse HEAD) sudo -E docker compose up -d --build
   ```
   The first build takes about 5-10 minutes on 1 GB. Caddy fetches the certificate within a minute.
6. **Check:** `https://<RINGFENCE_DOMAIN>/health` shows `"status":"ok"` and the commit you built.
   Open `/console.html`, log in with your new password, then open `/field/` on a phone: with HTTPS
   the phone gets offline mode and GPS.

## Moving the data from Render (optional)

Render's free plan loses its database on every restart, so there is usually nothing worth moving:
the demo district is seeded again on first start. To move a database you do have (for example a
local one): stop the AWS app (`docker compose stop ringfence`), copy the file in with
`docker compose cp ringfence.db ringfence:/data/ringfence.db`, delete any `-wal`/`-shm` files next
to it, and start it again. Keep the same `RINGFENCE_HASH_SALT`, or stored phone hashes no longer match.

## Day to day

- **Deploy a new version:** `cd ~/ringfence && git pull && cd deploy/aws && GIT_COMMIT=$(git rev-parse HEAD) sudo -E docker compose up -d --build`.
  Take a backup first (below). `/health` then shows the new commit.
- **Backups to S3:** create a bucket, give the server credentials that may `s3:PutObject` on it
  (`aws configure` with a Lightsail/IAM access key limited to that bucket), install the AWS CLI
  (`sudo snap install aws-cli --classic`), then add to `crontab -e`:
  `0 * * * * BUCKET=<your-bucket> /home/ubuntu/ringfence/deploy/aws/backup-to-s3.sh`.
  Each copy is integrity-checked first (`scripts/backup_db.py`); a bad copy is never uploaded.
  Lightsail's automatic daily snapshots (instance > Snapshots) are a second, whole-server backup.
- **Logs:** `sudo docker compose logs -f ringfence`.
- **Rollback:** `git checkout <commit>` and the start command again. If the newer version added a
  database migration, restore the backup taken before it (docs/DEPLOY.md, section 6).

## Things that change on AWS

- **The URL.** Update `RINGFENCE_PUBLIC_URL` (set from `RINGFENCE_DOMAIN` by the compose file), the
  links in README and the submission, the Telegram webhook if you use one, and the GitHub
  `deploy` workflow's `SITE` if you switch it over from Render.
- **OpenStreetMap from a cloud address.** Nominatim refuses some shared cloud addresses (it did
  for Render); RingFence falls back to Photon. A Lightsail static IP is yours alone, so this is
  less likely, but set up drill areas early anyway: the public Overpass server can be busy for hours.
- **Cost control.** Stop or delete the instance after the hackathon; a static IP that is not
  attached to a running instance is billed.
