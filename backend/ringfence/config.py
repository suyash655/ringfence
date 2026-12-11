"""Settings from environment variables. Secrets are read here and never logged or returned."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")  # no-op if the file is missing; real env vars win

VALID_MODES = ("demo", "live")


@dataclass(frozen=True)
class Settings:
    mode: str
    db_path: Path
    gemini_api_key: str
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_whatsapp_from: str
    at_username: str
    at_api_key: str

    def integrations(self) -> dict[str, str]:
        """Which external services are configured. Names only, never values."""

        def state(*values: str) -> str:
            return "configured" if all(values) else "missing (mock mode)"

        return {
            "gemini": state(self.gemini_api_key),
            "twilio_whatsapp": state(
                self.twilio_account_sid, self.twilio_auth_token, self.twilio_whatsapp_from
            ),
            # the one real-phone channel; without a token the console's simulated phone is used instead
            "telegram": "configured"
            if os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
            else "missing (simulated phone)",
            # reserved keys only: no USSD adapter exists, so never call it "mock mode"
            "africas_talking_ussd": "not built (design only)",
        }


def usable_cpus() -> float:
    """CPUs this process may really use. In a container, os.cpu_count() reports the HOST's cores, so
    a 0.1-CPU free tier would still look like 8+ cores; the cgroup quota (v2 cpu.max, v1 cfs files)
    is the real limit. Falls back to os.cpu_count() where there is no quota (Windows, laptops)."""
    count = float(os.cpu_count() or 1)
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()[:2]
        if quota != "max":
            return min(count, int(quota) / int(period))
    except (OSError, ValueError):
        pass
    try:
        q = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text())
        p = int(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text())
        if q > 0 and p > 0:
            return min(count, q / p)
    except (OSError, ValueError):
        pass
    return count


def solver_workers() -> int:
    """CP-SAT worker threads. RINGFENCE_SOLVER_WORKERS wins; otherwise min(8, usable CPUs, at least 1),
    so a small host (e.g. a 0.1-CPU free tier) is not asked to run 8 search threads."""
    default = max(1, min(8, int(usable_cpus())))
    raw = os.getenv("RINGFENCE_SOLVER_WORKERS", "").strip()
    if not raw:
        return default
    try:
        n = int(raw)
    except ValueError:
        return default
    return max(1, min(n, 64))


def load_settings() -> Settings:
    mode = os.getenv("RINGFENCE_MODE", "demo").strip().lower()
    if mode not in VALID_MODES:
        raise ValueError(f"RINGFENCE_MODE must be one of {VALID_MODES}, got {mode!r}")
    db = Path(os.getenv("RINGFENCE_DB_PATH", "data/ringfence.db"))
    if not db.is_absolute():
        db = REPO_ROOT / db
    return Settings(
        mode=mode,
        db_path=db,
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
        twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
        twilio_whatsapp_from=os.getenv("TWILIO_WHATSAPP_FROM", ""),
        at_username=os.getenv("AT_USERNAME", ""),
        at_api_key=os.getenv("AT_API_KEY", ""),
    )


# Demo defaults that must never reach a shared deployment (values compared, never logged).
DEMO_DEFAULTS = {
    "RINGFENCE_APPROVAL_SECRET": "demo-approval-secret",
    "RINGFENCE_SESSION_SECRET": "demo-session-secret",
    "RINGFENCE_DEMO_PASSWORD": "ringfence-demo",
    "RINGFENCE_HASH_SALT": "demo-salt-change-me",
}


def public_deploy_problems() -> list[str]:
    """With RINGFENCE_PUBLIC_DEPLOY=1 the server refuses to start while any secret is missing,
    still a demo default, or too short. Returns the variable NAMES at fault, never their values."""
    if os.getenv("RINGFENCE_PUBLIC_DEPLOY", "0") != "1":
        return []
    bad = []
    for name, demo in DEMO_DEFAULTS.items():
        v = os.getenv(name, "")
        if not v or v == demo or len(v) < 12:
            bad.append(name)
    return bad
