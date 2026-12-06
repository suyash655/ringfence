"""Score the Intake extraction on evals/intake_cases.jsonl with whatever model is configured.

  uv run python scripts/eval_intake.py            # mode from RINGFENCE_LLM / GEMINI_API_KEY
  uv run python scripts/eval_intake.py --heldout  # 40 held-out cases (evals/intake_heldout.jsonl)
Writes docs/results/intake_eval_<mode>.json (or intake_heldout_<mode>.json). In mock mode this measures the MOCK-LLM rule set
(a regex baseline), NOT a language model; the output file and table say so.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from ringfence.agents import intake, llm  # noqa: E402
from ringfence.clients.http import ExternalAPIError  # noqa: E402

PACE_S = 6.5  # seconds between live calls, to stay under the free tier's per-minute limit
HELDOUT_CAVEAT = (
    "40 held-out cases written after the intake prompt (intake.v2) was frozen; the prompt was not changed "
    "after seeing these results. Seven languages, SMS shorthand, typos, non-case messages and injection "
    "attempts. Still written by the developers, not real field messages: not a field-validated accuracy."
)


def main() -> int:
    heldout = "--heldout" in sys.argv
    src = "evals/intake_heldout.jsonl" if heldout else "evals/intake_cases.jsonl"
    cases = [
        json.loads(line) for line in (ROOT / src).read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    mode, model = llm.mode(), llm.model_label()
    results, fields_ok, fields_total, t0, n_calls = [], 0, 0, time.time(), 0
    for c in cases:
        out, errs = {}, []
        for attempt in range(4):  # free tier: about 10 requests a minute, so wait out a 429 and retry
            try:
                if mode != "mock" and n_calls:
                    time.sleep(PACE_S)
                n_calls += 1
                r = intake.extract(None, c["text"])
                out, errs = r["output"], r["errors"]
                break
            except ExternalAPIError as e:
                out, errs = {}, [f"api: {e}"]
                if "429" not in str(e) or attempt == 3:
                    break
                time.sleep(30)
        api_failed = any(str(x).startswith("api:") for x in errs)
        checks = {}
        for k, v in c["expect"].items():
            if k == "location_text_must_be_in_message":
                lt = out.get("location_text")
                checks[k] = (lt is None) or (lt.lower()[:20] in c["text"].lower())
            else:
                checks[k] = out.get(k) == v
        checks["schema_valid"] = not errs
        if api_failed:  # the API refused the call: no model answer to score, reported separately
            results.append({"id": c["id"], "pass": None, "checks": {}, "output": {}, "errors": errs})
            print(f"{c['id']:7} API ERROR (not scored): {errs[0]}")
            continue
        fields_ok += sum(checks.values())
        fields_total += len(checks)
        results.append(
            {"id": c["id"], "pass": all(checks.values()), "checks": checks, "output": out, "errors": errs}
        )
        print(
            f"{c['id']:7} {'PASS' if all(checks.values()) else 'FAIL'}  "
            + " ".join(f"{k}={'ok' if v else 'X'}" for k, v in checks.items())
        )
    n_pass = sum(bool(r["pass"]) for r in results)
    n_api = sum(r["pass"] is None for r in results)
    summary = {
        "mode": mode, "model": model,
        "label": "MOCK-LLM rule-based baseline, not a language model" if mode == "mock" else "language model",
        "cases": len(cases), "cases_scored": len(cases) - n_api, "api_errors_not_scored": n_api, "cases_passed": n_pass, "field_accuracy": round(fields_ok / fields_total, 3) if fields_total else None,
        "case_file": src,
        "caveat": HELDOUT_CAVEAT if heldout else
                  "16 author-written cases; the MOCK rules were written alongside them, so a mock score is in-sample "
                  "and says nothing about real messages. Not a field-validated accuracy.",
        "seconds": round(time.time() - t0, 1), "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }  # fmt: skip
    print(json.dumps(summary, indent=1))
    out = ROOT / "docs/results" / f"intake_{'heldout' if heldout else 'eval'}_{mode}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"summary": summary, "results": results}, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",  # LF on every OS, as .gitattributes expects
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
