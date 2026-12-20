# Deploying RingFence

What was **verified** on the dev machine is marked ✅. What was **written but not run** there is
marked ⚠️ UNVERIFIED, with the reason. Facts about outside platforms that may change are marked
*(verify)*.

## 1. Local (the demo setup) ✅

```sh
./scripts/setup.sh        # or scripts\setup.ps1 on Windows: installs deps, copies .env.example -> .env
./scripts/run.sh          # dev server with reload on http://127.0.0.1:8000
```

`python scripts/start.py` is the production-style start:
- it migrates the database;
- it seeds the DEMO district only where rows are missing (`INSERT OR IGNORE`), so restarts never duplicate or overwrite data;
- it serves on `0.0.0.0:$PORT` with 1 worker.

✅ Ran on an empty database: 4,010 real buildings loaded, `/health` and the console answered, login worked, and large responses were gzipped.
✅ Re-seeding a copy of the used dev database changed no row counts.

## 2. Docker ⚠️ build UNVERIFIED (no Docker, and WSL has no Linux distro here). Contents dry-run ✅

```sh
cp .env.example .env      # then set the secrets: see section 4
docker compose up -d --build
open http://127.0.0.1:8000
```

- `Dockerfile`:
  - `python:3.13-slim` base;
  - dependencies installed exactly from `uv.lock`, without dev tools;
  - runs as a non-root user;
  - `HEALTHCHECK` on `/health`;
  - the database lives in the `/data` volume.
- `.dockerignore` keeps `.env`, local databases, backups, tests and spikes out of the image. **Secrets are never baked into the image**: they come from `env_file: .env` at run time.
- ✅ **Dry run of the image contents** (no Docker needed):
  - copied exactly the Dockerfile's `COPY` set (62 files: no `.env`, no database);
  - `uv sync --frozen --no-dev --no-install-project` into a fresh environment (pytest, ruff and pre-commit absent);
  - started `scripts/start.py` with the database in a separate data folder;
  - the HEALTHCHECK command passed, 4,010 buildings loaded, login and the planner agent worked.

  This ran on Windows Python 3.13, **not** the `python:3.13-slim` Linux image, so a real `docker build` is still to do.
- Compose publishes the port only on `127.0.0.1`. Put a TLS reverse proxy (Caddy or nginx) in front for anything public.

## 3. Alternative free host: Hugging Face Spaces (Docker) ⚠️ UNTESTED

**The live demo runs on Render** (free plan, `https://ringfence.onrender.com`). Render's free plan has 0.1 CPU and 512 MB, sleeps after 15 idle minutes, and loses files on restart. Hugging Face Spaces is kept here as an untested option; nobody has deployed it.

**Render settings for version 2** (set in the Render dashboard → Environment; never commit values):
- `RINGFENCE_SOLVER_WORKERS=1`: the free plan has 0.1 CPU. Since 10 Dec the default also reads the container's CPU quota, so it should pick 1 by itself; `/health` shows `solver_workers` and `usable_cpus` to check.
- `GEMINI_API_KEY`: a free-tier key, pasted by the account owner. The daily per-district call cap stays on. Free-tier terms rule out real personal data: the site is synthetic-only, and redaction runs before every model call.
- After deploying: `uv run python scripts/time_solver.py --url https://ringfence.onrender.com` and add the row to `docs/RESULTS.md` §8d.
- **Deploys do not start by themselves.** Render's "auto-deploy on commit" is on, but it deployed
  only once (7 Dec); PRs #4-#8 were not deployed until someone pressed **Manual Deploy → Deploy
  latest commit** (19 Dec). `.github/workflows/deploy.yml` now does this after CI passes on main:
  add the repository secret `RENDER_DEPLOY_HOOK_URL` (Render → ringfence → Settings → Deploy Hook;
  keep it private) and the workflow triggers the deploy, then waits until `/health` shows the new
  commit. Without the secret it only prints a warning.
- **Which version is live:** `/health` → `commit` (Render sets `RENDER_GIT_COMMIT`; Docker builds
  take `--build-arg GIT_COMMIT=...`).
- **OpenStreetMap from Render:** Nominatim answers HTTP 629 to Render's shared address, so place
  search falls back to Photon (same OSM data). Overpass (buildings) can be busy for hours; the
  app tries 3 rounds, then the drill page offers **Try again**.
- **Moving off Render:** `docs/DEPLOY_AWS.md` (one AWS server, Docker, Caddy HTTPS, data kept).
- Keep-awake for the judging window: set the repository variable `RINGFENCE_URL` to enable `.github/workflows/keepalive.yml`, check Render's free hours first, and turn it off after judging. Facts about Hugging Face are *(verify)* against its current docs.

1. **Export the files** (takes the committed code only, so `.env` and databases can't leak):
   `uv run python scripts/export_hf_space.py ../ringfence-space`
   The folder gets the Space README with its settings header (`sdk: docker`, `app_port: 8000`).
2. **Create the Space:** huggingface.co → New Space → SDK **Docker** → Blank → Public → free CPU.
3. **Upload:** Space → *Files* → *Add file* → *Upload files*, drag in everything inside
   `../ringfence-space` (keep the folders), commit. *(verify: the web uploader handles the two small
   PNG icons; if a `git push` is used instead, PNGs may need Git LFS/Xet.)*
4. **Settings → Variables and secrets.** Add as **secrets** (generate each with
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`):
   `RINGFENCE_APPROVAL_SECRET`, `RINGFENCE_SESSION_SECRET`, `RINGFENCE_HASH_SALT`, and
   `RINGFENCE_DEMO_PASSWORD` (choose one you will give the judges). Add as **variables**:
   `RINGFENCE_PUBLIC_DEPLOY=1`, `RINGFENCE_MODE=demo`, `RINGFENCE_TELEGRAM_POLL=0`.
   Optional: `GEMINI_API_KEY` as a secret, to show the live model. Judges then spend your free-tier
   quota; the per-district daily call cap limits it, and an empty key falls back to MOCK-LLM.
5. **Wait for the build** (a few minutes), then open the Space URL, `/health.html` and `/console.html`.
   Put the URL and the console password in the submission.
6. Free Spaces have **no persistent disk** and sleep when idle *(verify)*: the demo database is
   rebuilt from the seed on each start. That is fine for synthetic demo data, not for real use.

The container runs as uid 1000 (`Dockerfile`), which Hugging Face Spaces expect *(verify)*. A real
`docker build` has still not been run on the dev machine; the Space build will be the first one.

## 4. Secrets and the shared-deployment guard ✅

Set `RINGFENCE_PUBLIC_DEPLOY=1` on any deployment other people can reach. The server then **refuses
to start** while any of these is unset, still a demo default, or shorter than 12 characters:
- `RINGFENCE_APPROVAL_SECRET`
- `RINGFENCE_SESSION_SECRET`
- `RINGFENCE_DEMO_PASSWORD`
- `RINGFENCE_HASH_SALT`

✅ Verified: with demo values it exits and names only the variables, never their values. Covered by
`backend/tests/test_deploy.py`.

Generate values with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

**Changing `RINGFENCE_HASH_SALT` on an existing database** breaks matching of stored phone hashes.
Set it once, before the first real message.

## 5. Backups ✅

```sh
uv run python scripts/backup_db.py --dest backups --keep 14
```

- Uses SQLite's online backup API, so it is safe while the server runs (a plain file copy is not safe in WAL mode).
- Checks every copy with `PRAGMA integrity_check` and the approval ledger's hash chain. A copy that fails is deleted and the script exits 1.
- Keeps the newest N copies.

✅ Run against the live dev database while the server was serving: integrity `ok`, ledger chain
intact. Rotation is covered by a test.

Schedule it with cron (`0 * * * *`) or Windows Task Scheduler. With Docker:
`docker compose exec ringfence python scripts/backup_db.py --dest /data/backups`.

**Restore:**
1. Stop the server.
2. Copy the chosen `ringfence-<time>.db` over `RINGFENCE_DB_PATH`.
3. Delete any `-wal`/`-shm` files next to it.
4. Start the server.

## 6. Rollback

Each layer is a separate git commit, so code rollback is `git checkout <commit>`, then a rebuild or restart.

Migrations are **forward-only** and checksummed: the server refuses an edited migration. So:
1. **Before every deploy,** take a backup (section 5).
2. **To roll back code that added a migration,** restore the backup taken before that deploy, then start the older code.
3. **If no migration changed,** roll back the code only. The data stays.

Rehearsal note: a code-only rollback was not rehearsed separately. Migration `001` is the only one
so far.

## 7. Scaling limits (honest)

- **Single worker by design.** SQLite allows one writer, and request metrics are in-process. Measured capacity on one laptop worker is in `docs/RESULTS.md` (108–213 req/s of console traffic across two runs).
- **Several districts:** run one instance per district, or move to Postgres. Every top-level table already carries `district_id`; child tables (targets, run steps) hang off a parent that does. The Postgres move is **not built**.
- **Planner:** about 25 s for 12 rings and 40 teams with the 20 s solver limit (measured). Runs are one at a time per district.
