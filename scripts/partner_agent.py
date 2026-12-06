"""Run the SIMULATED partner agent as its own process, against any RingFence server, over A2A.

  uv run python scripts/partner_agent.py --url http://127.0.0.1:8000 --key rfp_...
  uv run python scripts/partner_agent.py --url ... --key ... --text "Man 40 with watery diarrhoea near the market"

The key comes from the console (Partners · A2A -> Create partner key). Pass it with --key or the
RINGFENCE_PARTNER_KEY environment variable; it is never printed. All content is scripted DEMO text.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from ringfence import partner_agent  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--url", default="http://127.0.0.1:8000", help="RingFence base URL (the agent card is read from it)"
    )
    ap.add_argument(
        "--key", default=os.getenv("RINGFENCE_PARTNER_KEY"), help="partner key (or RINGFENCE_PARTNER_KEY)"
    )
    ap.add_argument("--text", help="send one report_case with this text instead of the built-in script")
    a = ap.parse_args()
    if not a.key:
        print("A partner key is needed: console -> Partners · A2A -> Create partner key.", file=sys.stderr)
        return 2
    script = [{"skill": "report_case", "text": a.text}] if a.text else None
    log = asyncio.run(partner_agent.run(a.url.rstrip("/"), a.key, script))
    print(json.dumps(log, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
