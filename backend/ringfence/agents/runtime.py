"""Agent runtime: plan -> tool -> observe -> decide, with hard limits and a full audit trail.

Why not Google ADK or another framework: the loop here is ~150 lines, every step is written to
SQLite as it happens (agent_runs / agent_steps / tool_calls), and the limits below are enforced
in one place we can test. A framework would add a dependency and hide exactly the parts a judge
or an auditor needs to see.

Limits per run: steps, model calls, tokens, wall-clock deadline, schema-repair retries.
Daily cap: model calls per district per UTC day (ops_settings), so a loop or a flood of
messages cannot run up a bill.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from ringfence.agents import llm
from ringfence.agents.schema import validate
from ringfence.db import dumps, get_setting, new_id, set_setting

PROMPTS = Path(__file__).parent / "prompts"


class AgentStop(Exception):
    """A limit or guardrail stopped the run. Recorded, never silently swallowed."""

    def __init__(self, reason: str, status: str = "stopped"):
        super().__init__(reason)
        self.status = status


class ToolNotAllowed(AgentStop):
    def __init__(self, tool: str):
        super().__init__(f"tool {tool!r} is not on this agent's allowlist", status="blocked")


@dataclass
class Limits:
    max_steps: int = 40
    max_llm_calls: int = 6
    max_tokens: int = int(os.getenv("RINGFENCE_MAX_TOKENS_PER_RUN", "20000"))
    timeout_s: float = 300.0  # room for "plan again with more time" (40 s per try) on a slow computer
    schema_retries: int = 2


def prompt(name: str) -> tuple[str, str]:
    """Prompts are versioned files: <name>.v<N>.md. Returns (text, 'name.vN@sha8')."""
    files = sorted(PROMPTS.glob(f"{name}.v*.md"), key=lambda p: int(p.stem.split(".v")[-1]))
    if not files:
        raise FileNotFoundError(f"no prompt file for {name}")
    f = files[-1]
    text = f.read_text(encoding="utf-8")
    return text, f"{f.stem}@{hashlib.sha256(text.encode()).hexdigest()[:8]}"


def wrap_untrusted(label: str, text: str) -> str:
    """Untrusted text goes to the model as a JSON string value inside a labelled field, so it can
    never close the instruction block. The system prompt says such fields are data only."""
    return json.dumps({label: text}, ensure_ascii=False)


_NUM = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")


def ungrounded_numbers(text: str, facts) -> list[str]:
    """Every number the model writes must appear in the facts it was given (no invented figures)."""
    allowed = set(_NUM.findall(json.dumps(facts)))
    allowed |= {str(int(float(x))) for x in allowed if "." in x}  # 12.0 may be written as 12
    return [n for n in _NUM.findall(text) if n not in allowed and n.lstrip("-") not in allowed]


def recover_interrupted(conn: sqlite3.Connection) -> int:
    """At startup: a run still 'running' was cut off by a restart. Say so instead of leaving it."""
    cur = conn.execute(
        "UPDATE agent_runs SET status='failed', error='interrupted: server restarted mid-run', ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE status='running'",
    )
    return cur.rowcount


def busy(conn: sqlite3.Connection, district_id: str, agent: str, minutes: int = 5) -> str | None:
    """One planner / follow-up run at a time per district (double clicks, retried requests)."""
    r = conn.execute(
        "SELECT id FROM agent_runs WHERE district_id=? AND agent=? AND status='running'"
        " AND started_at >= strftime('%Y-%m-%dT%H:%M:%fZ','now', ?) LIMIT 1",
        (district_id, agent, f"-{minutes} minutes"),
    ).fetchone()
    return r[0] if r else None


def start_alone(
    conn: sqlite3.Connection, district_id: str, agent: str, make
) -> tuple[str | None, Run | None]:
    """Check that no such run is in progress and register the new one in ONE write transaction, so two
    requests at the same moment cannot both pass the check. Returns (other run id, None) or (None, run)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        other = busy(conn, district_id, agent)
        run = None if other else make()
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return other, run


class Run:
    def __init__(self, conn: sqlite3.Connection, district_id: str, agent: str, trigger: str, inp: dict,
                 *, tools: set[str], prompt_version: str | None = None, limits: Limits | None = None):  # fmt: skip
        self.conn, self.district_id, self.agent = conn, district_id, agent
        self.allowed = tools
        self.limits = limits or Limits()
        self.id = new_id("run")
        self.idx = 0
        self.llm_calls = 0
        self.tokens_in = self.tokens_out = 0
        self.t0 = time.monotonic()
        self.llm_mode = llm.mode()
        conn.execute(
            "INSERT INTO agent_runs(id, district_id, agent, trigger, status, llm_mode, model, prompt_version, input_json)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (self.id, district_id, agent, trigger, "running", self.llm_mode, llm.model_label(), prompt_version, dumps(inp)),
        )  # fmt: skip

    # -- recording ---------------------------------------------------------------------------------
    def step(self, kind: str, summary: str, data=None) -> int:
        self._check_limits()
        self.idx += 1
        self.conn.execute(
            "INSERT INTO agent_steps(run_id, idx, kind, summary, data_json) VALUES (?,?,?,?,?)",
            (self.id, self.idx, kind, summary[:500], dumps(data) if data is not None else None),
        )
        self.conn.execute("UPDATE agent_runs SET steps=? WHERE id=?", (self.idx, self.id))
        return self.idx

    def guardrail(self, rule: str, action: str, detail: str, event_id: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO guardrail_events(district_id, run_id, event_id, rule, action, detail) VALUES (?,?,?,?,?,?)",
            (self.district_id, self.id, event_id, rule, action, detail[:500]),
        )
        self.idx += 1
        self.conn.execute(
            "INSERT INTO agent_steps(run_id, idx, kind, summary) VALUES (?,?,?,?)",
            (self.id, self.idx, "guardrail", f"{rule}: {action} - {detail}"[:500]),
        )

    def _check_limits(self) -> None:
        if get_setting(self.conn, "kill_switch", "off") == "on":
            raise AgentStop("kill switch is ON: agents are paused", status="blocked")
        if self.idx >= self.limits.max_steps:
            raise AgentStop(f"step limit {self.limits.max_steps} reached")
        if time.monotonic() - self.t0 > self.limits.timeout_s:
            raise AgentStop(f"time limit {self.limits.timeout_s:.0f}s reached")

    # -- tools -------------------------------------------------------------------------------------
    def tool(self, name: str, args: dict, fn):
        if name not in self.allowed:
            self.guardrail("tool_allowlist", "blocked", f"{self.agent} tried {name}")
            raise ToolNotAllowed(name)
        idx = self.step("tool", f"{name}({_short(args)})", args)
        t = time.perf_counter()
        try:
            res = fn()
        except Exception as e:
            ms = int((time.perf_counter() - t) * 1000)
            self.conn.execute(
                "INSERT INTO tool_calls(run_id, step_idx, tool, args_json, ok, error, ms) VALUES (?,?,?,?,0,?,?)",
                (self.id, idx, name, dumps(args), f"{type(e).__name__}: {e}"[:500], ms),
            )
            raise
        ms = int((time.perf_counter() - t) * 1000)
        self.conn.execute(
            "INSERT INTO tool_calls(run_id, step_idx, tool, args_json, result_json, ok, ms) VALUES (?,?,?,?,?,1,?)",
            (self.id, idx, name, dumps(args), dumps(_compact(res)), ms),
        )
        return res

    # -- model -------------------------------------------------------------------------------------
    def llm_json(self, task: str, system: str, user: str, schema: dict, payload: dict, *, check=None) -> dict:
        """Call the model, validate against `schema` (and the optional `check(out) -> [errors]`),
        retry with the errors fed back at most `schema_retries` times, then stop."""
        last_errs: list[str] = []
        for attempt in range(self.limits.schema_retries + 1):
            self._spend_guard()
            u = (
                user
                if not last_errs
                else user
                + "\n\nYour previous answer was rejected: "
                + "; ".join(last_errs[:5])
                + ". Answer again, JSON only."
            )
            self.llm_calls += 1
            out, usage = llm.complete_json(task, system, u, schema, payload)
            if usage.get("redactions"):
                self.step("observe", f"privacy: {usage['redactions']} name/phone redaction(s) before model:{task}",
                          {"redactions": usage["redactions"]})  # fmt: skip
            self.tokens_in += usage.get("tokens_in", 0)
            self.tokens_out += usage.get("tokens_out", 0)
            self.conn.execute(
                "UPDATE agent_runs SET tokens_in=?, tokens_out=? WHERE id=?", (self.tokens_in, self.tokens_out, self.id)
            )  # fmt: skip
            errs = validate(out, schema) or (check(out) if check else [])
            self.step("plan" if attempt == 0 else "observe", f"model:{task} attempt {attempt + 1}" + (" REJECTED" if errs else " ok"),
                      {"output": out, "errors": errs, "usage": usage})  # fmt: skip
            if not errs:
                return out
            last_errs = errs
        raise AgentStop(
            f"model output for {task} failed validation {self.limits.schema_retries + 1} times: {last_errs[:3]}",
            status="failed",
        )

    def _spend_guard(self) -> None:
        self._check_limits()
        if self.llm_calls >= self.limits.max_llm_calls:
            raise AgentStop(f"model-call limit {self.limits.max_llm_calls} per run reached")
        if self.tokens_in + self.tokens_out >= self.limits.max_tokens:
            raise AgentStop(f"token budget {self.limits.max_tokens} per run reached")
        if self.llm_mode == "mock":
            return
        key = f"llm_calls:{self.district_id}:{time.strftime('%Y-%m-%d', time.gmtime())}"
        used = int(get_setting(self.conn, key, "0"))
        cap = int(os.getenv("RINGFENCE_MAX_LLM_CALLS_PER_DAY", "200"))
        if used >= cap:
            self.guardrail("daily_llm_cap", "blocked", f"{used}/{cap} model calls today")
            raise AgentStop(f"daily model-call cap {cap} reached", status="blocked")
        set_setting(self.conn, key, str(used + 1))

    # -- end ---------------------------------------------------------------------------------------
    def finish(self, output: dict, status: str = "succeeded") -> dict:
        self.idx += 1
        self.conn.execute(
            "INSERT INTO agent_steps(run_id, idx, kind, summary, data_json) VALUES (?,?,?,?,?)",
            (self.id, self.idx, "final", str(output.get("action", status))[:500], dumps(output)),
        )
        self.conn.execute(
            "UPDATE agent_runs SET status=?, output_json=?, steps=?, ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (status, dumps(output), self.idx, self.id),
        )
        return {"run_id": self.id, "status": status, "llm_mode": self.llm_mode, **output}

    def fail(self, err: Exception) -> dict:
        status = err.status if isinstance(err, AgentStop) else "failed"
        self.idx += 1
        self.conn.execute(
            "INSERT INTO agent_steps(run_id, idx, kind, summary) VALUES (?,?,?,?)",
            (self.id, self.idx, "error", f"{type(err).__name__}: {err}"[:500]),
        )
        self.conn.execute(
            "UPDATE agent_runs SET status=?, error=?, steps=?, ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (status, f"{type(err).__name__}: {err}"[:500], self.idx, self.id),
        )
        return {"run_id": self.id, "status": status, "llm_mode": self.llm_mode, "error": str(err)}


def _short(args: dict) -> str:
    s = ", ".join(f"{k}={v}" for k, v in args.items())
    return s if len(s) < 120 else s[:117] + "..."


def _compact(res):
    """Tool results can be large (whole plans); keep the audit row readable."""
    s = dumps(res)
    if len(s) <= 4000:
        return res
    if isinstance(res, dict):
        return {
            k: (v if len(dumps(v)) < 400 else f"<{type(v).__name__}, {len(dumps(v))} chars>")
            for k, v in res.items()
        }
    return f"<{type(res).__name__}, {len(s)} chars>"
