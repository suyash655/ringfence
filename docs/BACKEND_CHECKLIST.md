# Backend checklist: what RingFence has, and what it deliberately leaves out

A popular list of "backend things a demo forgets" has 33 items. This page goes through each one for
RingFence as it is today: **one district, one server process, one SQLite file**, sized for a district
health office. Items marked *not needed* are big-system tools (many servers, many databases). Adding
them here would add moving parts without making the response safer.

| Item | RingFence | Where |
|---|---|---|
| Load balancing | Not needed: one process serves one district. | - |
| Reverse proxies | Only in the hosted demo (Hugging Face's proxy in front). Locally, none. | `deploy/huggingface` |
| API gateways | No separate gateway; the app checks the session, district scope and phone sign-in rate limits itself. | `web.py`, `api.py` |
| CI/CD | **CI**: lint and the full test suite on every push (runs once the code is on GitHub). No automatic deploy (deploys are manual on purpose). | `.github/workflows/ci.yml` |
| Docker | Yes. | `Dockerfile`, `docker-compose.yml` |
| Kubernetes | Not needed. | - |
| Service discovery | Not needed: one service. | - |
| Circuit breakers | Partial: each outside service has timeouts and a retry limit, and the console shows a channel as FAILING. There is no breaker that stops calling a failing service. | `clients/http.py`, `channels.py` |
| Timeouts | Yes: every outside call, each agent run (120 s), and each planner solve. | `clients/http.py`, `agents/runtime.py` |
| Retries | Yes: outside calls retry; Telegram messages that fail are queued and retried. | `clients/http.py`, `outbox.py` |
| Exponential backoff | Yes, with jitter, for outside calls; 30 s → 15 min for queued Telegram messages; Telegram polling backs off too. | `clients/http.py`, `outbox.py`, `telegram_bot.py` |
| Idempotency | Yes: field-phone batches carry a key and are applied once; A2A message ids do the same; a resent DONE uses kits once; dispatch can't send twice. | `field.py`, `a2a_server.py`, `visits.py`, `approvals.py` |
| Message queues | Yes, in the database: every incoming report is saved as an event before it is handled; failed outgoing Telegram messages wait in the outbox. | `inbound.py`, `outbox.py` |
| Pub/Sub | Not needed. | - |
| Event-driven architecture | Partial: incoming messages become events that registered handlers process. | `inbound.py`, `agents/` |
| Distributed transactions | Not needed: one database, real transactions (`BEGIN IMMEDIATE`). | `approvals.py`, `db.py` |
| Saga pattern | Not needed. | - |
| Dead letter queues | Yes: a Telegram message that fails 5 times is given up and the officer gets an URGENT warning to phone the team. | `outbox.py`, `alerts.py` |
| Cron jobs | No scheduler. Backups are a script you run (`scripts/backup_db.py`); a background thread retries the outbox every 15 s. | `scripts/backup_db.py`, `outbox.py` |
| WebSockets | No. The console refreshes every 6 s while visible. Good enough for one office. | `frontend/js/console.js` |
| Server-Sent Events | No (same reason). | - |
| Database indexing | Yes: indexes on every list the console reads. | `migrations/*.sql` |
| Query optimization | Basic: indexed lookups, chunked `IN` lists. Not profiled under load. | `approvals.py` |
| N+1 queries | Some remain (a field report looks buildings up one at a time, up to 60). Fine at this size. | `visits.py` |
| Connection pooling | No pool: SQLite opens in microseconds; WAL mode and a 5 s busy timeout handle overlapping writes. | `db.py` |
| Read replicas | Not needed. | - |
| Sharding | Not needed. A real multi-district rollout would run one instance per district. | - |
| Partitioning | Not needed. | - |
| Replication | No. Protection is backups (`backups/`), not a second live copy. | `scripts/backup_db.py` |
| Leader election | Not needed. | - |
| CAP theorem | One node: always consistent; if the server is down, nothing works (field phones queue reports offline and send them later). | `frontend/field` |
| Eventual consistency | Only on field phones (offline queue). The server is strongly consistent. | `field.py` |
| Optimistic locking | Yes: the approval fingerprint. If any planned building changes after approval, dispatch is refused. | `approvals.py` |
| Pessimistic locking | Yes: dispatch claims the plan inside a write lock. | `approvals.py` |
| Distributed locks | Not needed: in-process locks guard the background threads. | `scenario.py`, `clients/http.py` |

## Known gaps a real deployment would need (not built)

- Real officer accounts. The demo has no officer log-in: any visitor plays the officer. Live mode gives nobody officer access until real sign-in is built.
- The phone sign-in lockout is kept in memory and resets when the server restarts.
- Automatic, scheduled, off-machine backups.
