# The five agents

| Agent | File | Prompt |
|---|---|---|
| Intake | `intake.py` | `prompts/intake.v2.md` |
| Planner | `planner_agent.py` | `prompts/repair.v1.md`, `prompts/explain.v1.md` |
| Coordinator | `coordinator.py` | `prompts/coordinator.v2.md` |
| Follow-up | `followup.py` | `prompts/summary.v1.md` |
| Field watch | `fieldwatch.py` | `prompts/fieldwatch.v1.md` |

- `runtime.py` gives every run its allowed tools, its limits (steps, calls, tokens, time) and its audit trail.
- `llm.py` picks the model: Gemini, or the labelled rule-based MOCK-LLM when there is no key.
- `schema.py` checks every model answer. An answer that fails goes back to the model with the errors, at most twice.

No agent has a tool to approve or dispatch a plan. Test them all: `uv run python scripts/eval_agents.py`.
