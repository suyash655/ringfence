"""Health check: is the toolchain right, is .env sane, and does the running API answer?

Usage:  uv run python scripts/healthcheck.py [--url http://127.0.0.1:8000]
Exit code 0 = no FAIL lines (WARN is fine: it means that integration runs in mock mode).
Stdlib only, so it also works before dependencies are installed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
results: list[tuple[str, str, str]] = []


def mark(status: str, what: str, detail: str = "") -> None:
    results.append((status, what, detail))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--skip-api", action="store_true", help="only check the local setup")
    a = ap.parse_args()

    v = sys.version_info
    mark("PASS" if v >= (3, 12) else "FAIL", "python >= 3.12", f"{v.major}.{v.minor}.{v.micro}")
    mark(
        "PASS" if shutil.which("uv") else "FAIL",
        "uv on PATH",
        shutil.which("uv") or "install: pip install uv",
    )
    venv = Path(os.environ.get("UV_PROJECT_ENVIRONMENT") or ROOT / ".venv")
    mark("PASS" if venv.exists() else "FAIL", "virtual env exists", f"{venv} (run scripts/setup)")
    env = ROOT / ".env"
    if not env.exists():
        mark("FAIL", ".env exists", "run scripts/setup (copies .env.example)")
    else:
        keys = {
            line.split("=", 1)[0].strip()
            for line in env.read_text().splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        }
        example = {
            line.split("=", 1)[0].strip()
            for line in (ROOT / ".env.example").read_text().splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        }
        missing = sorted(example - keys)
        mark("WARN" if missing else "PASS", ".env has every key in .env.example", ", ".join(missing))
    mark("PASS" if (ROOT / ".git" / "hooks" / "pre-commit").exists() else "WARN", "pre-commit hook installed")

    if not a.skip_api:
        try:
            with urllib.request.urlopen(a.url + "/health", timeout=5) as r:  # noqa: S310 (local URL)
                h = json.load(r)
            mark(
                "PASS" if h.get("status") == "ok" else "FAIL", "API /health", f"{a.url} mode={h.get('mode')}"
            )
            for name, state in h.get("integrations", {}).items():
                mark("PASS" if state == "configured" else "WARN", f"integration: {name}", state)
        except OSError as e:
            mark("FAIL", "API /health", f"{a.url} not reachable ({e.__class__.__name__}); start scripts/run")

    for status, what, detail in results:
        print(f"{status:4}  {what:40} {detail}")
    fails = sum(1 for s, _, _ in results if s == "FAIL")
    print(f"\n{len(results)} checks, {fails} FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
