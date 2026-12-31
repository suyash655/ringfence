# Backend

| Job | Files |
|---|---|
| Plan, prove, and find the least help that works | `planner.py` (OR-Tools CP-SAT) |
| Check every plan again, sharing no code with the planner | `checker.py` |
| Approve one exact plan with a code, and keep the ledger | `approvals.py` |
| Rings and buildings | `geo.py`, `districts.py`, `treatment.py` |
| Stop bad messages | `guardrails.py`, `privacy.py`, `inbound.py` |
| Read, plan, coordinate, follow up, watch | [`agents/`](agents/README.md) |
| Partner agents over A2A | `a2a_server.py`, `partner_agent.py` (simulated partner) |
| Real outbreak replays | `scenario.py`, with [`data/incidents/`](../../data/incidents/README.md) |
| API routes, one file per area | `routes/` |
| Outside services, each with a labelled mock | `clients/` |
| Database | `db.py`, `migrations/` |

More: [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md).
