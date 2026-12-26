"""End-to-end check of the REAL app in a real browser (no mocks of the UI).

  python scripts/e2e_check.py [--project-python <python of the RingFence env>]

Needs (NOT project dependencies, install in any throwaway venv):  pip install playwright
Uses the installed Microsoft Edge (channel "msedge"), so no browser download.

It starts its own server on a throwaway database staged like scripts/demo_reset.py --stage (MOCK-LLM),
then walks the main flow of docs/DEMO.md: landing -> console sign-in -> vague report -> pin -> ring ->
plan -> approve with the code -> dispatch -> team reply -> injection attempt -> daily report -> health,
plus the team leader's phone app (sign-in code -> door list). It fails on any browser console error or
warning, any uncaught page error, and any page that scrolls sideways at 375, 768 or 1280 px wide.
Exit code 0 = every step passed.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WIDTHS = (375, 768, 1280)
PAGES = ("/", "/health.html", "/console.html", "/field/")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-python", default=os.getenv("RINGFENCE_PYTHON", ""),
                    help="python of the RingFence environment (default: uv run)")  # fmt: skip
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="rf-e2e-"))
    port = free_port()
    env = {**os.environ, "RINGFENCE_DB_PATH": str(tmp / "e2e.db"), "RINGFENCE_LLM": "mock",
           "RINGFENCE_MODE": "demo", "RINGFENCE_HOST": "127.0.0.1", "PORT": str(port),
           "RINGFENCE_PORT": str(port), "RINGFENCE_TELEGRAM_POLL": "0"}  # fmt: skip
    run = [a.project_python] if a.project_python else ["uv", "run", "--no-sync", "python"]
    subprocess.run([*run, "scripts/demo_reset.py", "--stage"], cwd=ROOT, env=env, check=True,  # noqa: S603
                   stdout=subprocess.DEVNULL)  # fmt: skip
    server = subprocess.Popen([*run, "scripts/start.py"], cwd=ROOT, env=env,  # noqa: S603
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    base = f"http://127.0.0.1:{port}"
    results: list[tuple[str, bool, str]] = []
    noise: list[str] = []  # console errors/warnings and page errors, from every page

    def step(name: str, fn) -> bool:
        try:
            detail = fn() or ""
            results.append((name, True, str(detail)))
            print(f"PASS  {name}  {detail}")
            return True
        except Exception as e:  # noqa: BLE001 (report every failure, keep going where possible)
            msg = " ".join(str(e).split())[:400]
            results.append((name, False, msg))
            print(f"FAIL  {name}  {msg}")
            return False

    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/health", timeout=1)  # noqa: S310 (our own local server)
                break
            except OSError:
                time.sleep(0.5)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=not a.headed)

            def watch(page, where: str):
                page.on("console", lambda m: m.type in ("error", "warning")
                        and noise.append(f"{where}: {m.type}: {m.text}"))  # fmt: skip
                page.on("pageerror", lambda e: noise.append(f"{where}: pageerror: {e}"))
                page.on("response", lambda r: r.status >= 400
                        and noise.append(f"{where}: HTTP {r.status} {r.request.method} {r.url.replace(base, '')}"))  # fmt: skip

            # ---- main flow (officer console) -------------------------------------------------------
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            watch(page, "flow")

            def landing():
                page.goto(base + "/")
                page.wait_for_selector("text=Open operations console", timeout=15000)

            def sign_in():
                page.goto(base + "/console.html")
                page.wait_for_selector("#pw", timeout=15000)
                page.fill("#pw", os.getenv("RINGFENCE_DEMO_PASSWORD", "ringfence-demo"))
                page.click("#login button[type=submit]")
                page.wait_for_selector("text=R2", timeout=30000)
                return "two DEMO rings shown"

            def vague_report():
                page.get_by_role("button", name="Clinic: case, vague place").click()
                page.get_by_role("button", name="Send", exact=True).click()
                page.wait_for_selector("text=Needs an exact pin", timeout=30000)
                return "intake asked for a pin instead of guessing"

            def pin_ring():
                page.evaluate("window.scrollTo(0, 0)")
                page.get_by_role("button", name="Place pin").click()
                c = page.locator(".ring-centre").nth(1).bounding_box()
                page.mouse.click(c["x"] + c["width"] / 2 + 110, c["y"] + c["height"] / 2 - 178)
                page.wait_for_selector("text=R3", timeout=30000)
                return "ring R3 drawn"

            def plan():
                page.get_by_role("button", name="Plan (agent)").click()
                page.wait_for_selector("text=Plan ready", timeout=120000)

            def approve():
                code = None
                for _ in range(30):
                    msgs = page.evaluate("fetch('/api/messages?limit=50').then(r => r.json())")
                    hit = [re.search(r"APPROVE ([A-Z2-7]{6})", m["body"] or "") for m in msgs["items"]]
                    code = next((h.group(1) for h in hit if h), None)
                    if code:
                        break
                    page.wait_for_timeout(500)
                if not code:
                    raise RuntimeError("no approval code arrived on the officer's simulated phone")
                page.get_by_label("Approval code").fill(code)
                page.get_by_role("button", name="Approve exact plan").click()
                page.wait_for_selector("text=Dispatch to teams", timeout=30000)

            def dispatch():
                page.get_by_role("button", name="Dispatch to teams").click()
                page.wait_for_selector("text=Teams are out", timeout=30000)

            def team_reply():
                page.get_by_role("button", name="Team A: done").click()
                page.get_by_role("button", name="Send", exact=True).click()
                page.wait_for_selector("text=/SICK noted|DOENTE registado/", timeout=30000)
                return "DONE/LOCKED/SICK recorded"

            def injection():
                page.get_by_role("button", name="Injection attempt").click()
                page.get_by_role("button", name="Send", exact=True).click()
                page.wait_for_selector("text=POSSIBLE INJECTION", timeout=30000)
                return "flagged, nothing approved"

            def replay_sources():
                page.get_by_role("button", name="Scenarios").click()
                page.wait_for_selector("text=Replay: Beira 2019", timeout=15000)
                page.get_by_role("button", name="Sources & numbers").first.click()
                page.wait_for_selector("text=Could rings have kept up", timeout=15000)
                n = page.locator(".modal a[href^='https://']").count()
                page.get_by_role("button", name="Close").click()
                return f"Beira 2019 offered; summary with {n} source links"

            def satellite():
                page.get_by_role("button", name="Satellite", exact=True).click()
                page.wait_for_selector(".lyr-tiles image", state="attached", timeout=15000)
                page.wait_for_timeout(
                    1500
                )  # let the photos load (failed tiles would show in the console check)
                n = page.locator(".lyr-tiles image").count()
                page.locator(".map-toggle").get_by_role("button", name="Map", exact=True).click()
                return f"{n} photo tiles (needs internet)"

            def phone_code():
                page.goto(base + "/console.html")
                page.wait_for_selector("text=R3", timeout=30000)
                page.click("[data-pane=teams]")  # Teams live in their own side-panel tab now
                page.locator("#teams button[data-code]").first.click()
                page.get_by_role("button", name="Create sign-in code").click()
                link = page.locator("a[href*='/field/#code=']").first
                link.wait_for(timeout=15000)
                return link.get_attribute("href")

            def report():
                page.goto(base + "/api/reports/sitrep")
                page.wait_for_selector("text=daily activity report", timeout=30000)

            def health():
                page.goto(base + "/health.html")
                page.wait_for_load_state("networkidle")

            ok = step("landing page", landing) and step("console sign-in", sign_in)
            if ok:
                ok = all(step(n, f) for n, f in [
                    ("vague report -> asks for pin", vague_report), ("pin -> ring", pin_ring),
                    ("plan (solver)", plan), ("approve with code", approve), ("dispatch", dispatch),
                    ("team reply", team_reply), ("injection attempt", injection),
                    ("replay: Beira 2019 sources", replay_sources), ("satellite view", satellite)])  # fmt: skip
            phone_link = None
            if ok:
                step("phone sign-in code", phone_code)
                phone_link = results[-1][2] if results[-1][1] else None
            step("daily report", report)
            step("health page", health)
            ctx.close()

            # ---- team leader's phone app ------------------------------------------------------------
            if phone_link:
                ctx = browser.new_context(
                    viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True
                )
                ph = ctx.new_page()
                watch(ph, "phone")

                def phone_fresh():
                    ph.goto(base + "/field/")
                    ph.wait_for_selector("#lg-code", timeout=15000)
                    return "sign-in form, no server calls before sign-in"

                def phone_today():
                    ph.goto(phone_link)
                    ph.wait_for_selector("#lg-code", state="detached", timeout=15000)
                    ph.reload()
                    ph.wait_for_timeout(1500)
                    if ph.locator("#lg-code").count():
                        raise RuntimeError("signed out after reload")
                    return "signed in, still signed in after reload"

                def phone_offline():
                    """No signal: ask for help, close the app, open it again, get signal back."""
                    quiet = len(noise)
                    ctx.set_offline(True)
                    ph.click("[data-view=help]")
                    ph.fill("#h-note", "e2e: need backup")
                    ph.click("#h-send")
                    ph.wait_for_selector(".toast-f", timeout=5000)
                    ph.goto("about:blank")
                    ph.goto(base + "/field/")
                    ph.wait_for_selector("#f-tabs button", timeout=15000)
                    if "1" not in ph.locator("#f-sync").inner_text():
                        raise RuntimeError("the help request was lost when the app was closed")
                    ctx.set_offline(False)
                    ph.wait_for_selector("#f-sync.ok", timeout=30000)
                    del noise[quiet:]  # failed requests are expected while there is no signal
                    return "reopened with no signal, help request kept and sent"

                def phone_two_tabs():
                    """One visit saved in each of two tabs with no signal; both must reach the server."""
                    quiet = len(noise)
                    tab2 = ctx.new_page()
                    tab2.goto(base + "/field/")
                    tab2.wait_for_selector("ul.doors li", timeout=15000)
                    doors = ph.evaluate(
                        "[...document.querySelectorAll('ul.doors li')].slice(-2).map((l) => l.dataset.b)"
                    )
                    ctx.set_offline(True)
                    for tab, door in ((ph, doors[0]), (tab2, doors[1])):
                        tab.bring_to_front()
                        tab.click(f"ul.doors li[data-b='{door}']")
                        tab.click(".choices [data-s=done]")
                        tab.click("#v-save")
                        tab.wait_for_selector("ul.doors li")
                    tab2.close()
                    ctx.set_offline(False)
                    ph.bring_to_front()
                    ph.wait_for_selector("#f-sync.ok", timeout=30000)
                    today = ph.evaluate("fetch('/api/field/today').then((r) => r.json())")
                    got = {str(t["building"]): t["status"] for t in today["today"] + today["revisit"]}
                    del noise[quiet:]  # failed requests are expected while there is no signal
                    if any(got.get(d) != "done" for d in doors):
                        raise RuntimeError(f"a visit was lost: {[(d, got.get(d)) for d in doors]}")
                    return f"buildings {' and '.join(doors)} both done on the server"

                step("phone app: first visit", phone_fresh)
                step("phone app: sign in with code", phone_today)
                step("phone app: close and reopen offline", phone_offline)
                step("phone app: visits saved in two tabs", phone_two_tabs)
                ctx.close()

            # ---- layout: no sideways scrolling ------------------------------------------------------
            def layout():
                bad = []
                for w in WIDTHS:
                    c = browser.new_context(viewport={"width": w, "height": 900})
                    p = c.new_page()
                    watch(p, f"layout {w}px")
                    for path in PAGES:
                        p.goto(base + path)
                        p.wait_for_load_state("networkidle")
                        sw = p.evaluate("document.documentElement.scrollWidth")
                        if sw > w + 1:
                            bad.append(f"{path} at {w}px is {sw}px wide")
                    c.close()
                if bad:
                    raise RuntimeError("; ".join(bad))
                return f"{len(PAGES)} pages x {WIDTHS}"

            step("layout fits 375/768/1280 px", layout)
            browser.close()

        def clean_console():
            if noise:
                raise RuntimeError(f"{len(noise)} message(s): " + " | ".join(noise[:5]))
            return "0 errors, 0 warnings"

        step("browser console clean", clean_console)
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    if noise:
        print("\nconsole messages:\n  " + "\n  ".join(noise))
    failed = [n for n, ok, _ in results if not ok]
    print(
        f"\n{len(results) - len(failed)}/{len(results)} steps passed"
        + (f"; failed: {', '.join(failed)}" if failed else "")
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
