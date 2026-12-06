"""Daily situation report (a printable page: the browser's "Save as PDF" makes the PDF) and an
de-identified case export (CSV). Both show only what RingFence records; nothing is projected.

Privacy: no free-text descriptions, no place descriptions, no names or phone numbers leave through
these routes, and case locations in the CSV are rounded to 3 decimals (about 100 m).
"""

from __future__ import annotations

import csv
import io
import sqlite3
from html import escape

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, Response

from ringfence import alerts, geo, services
from ringfence.config import load_settings
from ringfence.db import now, one, rows
from ringfence.web import current_user, get_db, log

router = APIRouter(prefix="/api/reports")

CSV_COLUMNS = ["case", "reported_at_utc", "response_day", "status", "age_band", "lat_100m", "lon_100m",
               "ring", "possible_duplicate_of", "synthetic"]  # fmt: skip


def _counted_cases(conn: sqlite3.Connection, district_id: str) -> list[dict]:
    return rows(
        conn,
        "SELECT c.*, r.label AS ring_label, d.label AS dup_label FROM cases c"
        " LEFT JOIN rings r ON r.case_id = c.id AND r.deleted_at IS NULL"
        " LEFT JOIN cases d ON d.id = c.duplicate_of"
        " WHERE c.district_id=? AND c.deleted_at IS NULL ORDER BY c.reported_at",
        (district_id,),
    )


def _data_label(conn: sqlite3.Connection, district_id: str) -> str:
    mode = load_settings().mode
    syn = one(
        conn,
        "SELECT coalesce(sum(synthetic),0) AS s, count(*) AS n FROM cases WHERE district_id=? AND deleted_at IS NULL",
        (district_id,),
    )
    if mode == "demo":
        return f"DEMO DATA: synthetic cases and teams ({syn['s']} of {syn['n']} cases marked synthetic); real OSM buildings"
    return f"LIVE mode: {syn['s']} of {syn['n']} cases marked synthetic"


def sitrep_data(conn: sqlite3.Connection, district_id: str) -> dict:
    d = one(conn, "SELECT * FROM districts WHERE id=?", (district_id,))
    dash = services.dashboard(conn, district_id)
    curve = services.response_curve(conn, district_id)
    today = curve["today"]
    cases = _counted_cases(conn, district_id)
    counted = [
        c for c in cases if c["status"] != "rejected" and not (c["duplicate_of"] and c["status"] == "closed")
    ]
    rings_ = [geo.ring_summary(conn, r["id"]) for r in rows(
        conn, "SELECT id FROM rings WHERE district_id=? AND deleted_at IS NULL ORDER BY created_at", (district_id,))]  # fmt: skip
    plan = dash["last_plan"]
    approval = None
    if plan:
        approval = one(
            conn,
            "SELECT created_at, channel FROM ledger WHERE district_id=? AND kind='approved' AND plan_id=?"
            " ORDER BY created_at DESC LIMIT 1",
            (district_id, plan["id"]),
        )
    return {
        "district": d,
        "today": today,
        "generated_at": now(),
        "data_label": _data_label(conn, district_id),
        "cases_total": len(counted),
        "cases_new_today": sum(1 for c in counted if c["day_index"] == today),
        "cases_need_pin": dash["cases_need_pin"],
        "cases_possible_duplicate_open": sum(
            1 for c in cases if c["duplicate_of"] and c["status"] not in ("closed", "rejected")
        ),
        "cases_rejected": sum(1 for c in cases if c["status"] == "rejected"),
        "by_age_band": _count(counted, "age_band"),
        "dash": dash,
        "curve": curve,
        "rings": rings_,
        "plan": plan,
        "approval": approval,
        "warnings": alerts.response_warnings(conn, district_id),
        "deaths_reported": sum(1 for c in counted if c["death_reported"]),
    }


def _cell(v):
    """Stop spreadsheet apps from running a cell as a formula (CSV injection)."""
    if not isinstance(v, str) or v[:1] not in ("=", "+", "-", "@", "\t", "\r"):
        return v
    try:
        float(v)  # a negative coordinate stays a number
        return v
    except ValueError:
        return "'" + v


def _count(items: list[dict], key: str) -> dict:
    out: dict = {}
    for it in items:
        k = it[key] or "not given"
        out[k] = out.get(k, 0) + 1
    return out


def _table(head: list[str], body: list[list]) -> str:
    th = "".join(f"<th>{escape(h)}</th>" for h in head)
    tr = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in r) + "</tr>" for r in body)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{tr or '<tr><td colspan=9>none</td></tr>'}</tbody></table>"


def render_sitrep(s: dict) -> str:
    d, dash = s["district"], s["dash"]
    place = d.get("geo_context") or f"{d['name']}, {d.get('country_name') or d['country']}"
    plan = s["plan"]
    if plan:
        plan_line = f"Latest team plan: {plan['status']} (created {plan['created_at']})"
        if s["approval"]:
            plan_line += f"; approved {s['approval']['created_at']} via {s['approval']['channel']}"
    else:
        plan_line = "No team plan yet."
    kpis = [
        ("Cases counted", s["cases_total"]),
        (f"New on day {s['today']}", s["cases_new_today"]),
        ("Open rings", dash["rings"]),
        ("Households reached (est.)", f"{dash['households_done']} / {dash['households_est']} ({dash['coverage_pct']}%)"),
        ("Deaths reported (flag on report)", s["deaths_reported"]),
        ("Hygiene kits in store", dash["kits_left"]),
    ]  # fmt: skip
    kpi_html = "".join(
        f"<div class=k><div class=l>{escape(k)}</div><div class=v>{escape(str(v))}</div></div>"
        for k, v in kpis
    )
    open_items = []
    if s["cases_need_pin"]:
        open_items.append(f"{s['cases_need_pin']} case(s) still need a map pin before a ring can be drawn.")
    if s["cases_possible_duplicate_open"]:
        open_items.append(
            f"{s['cases_possible_duplicate_open']} possible duplicate report(s) wait for an officer decision."
        )
    if dash["revisit"]:
        open_items.append(f"{dash['revisit']} door(s) were locked or refused and need a revisit.")
    if dash["kill_switch"] == "on":
        open_items.append("The kill switch is ON: agents, approvals and dispatch are paused.")
    days = [
        [x["day"], x["new_cases"], x["rings_opened"], x["households_reached"], f"{x['coverage_pct']}%"]
        for x in s["curve"]["days"]
    ]
    ring_rows = [
        [
            r["label"],
            r["state"],
            r["buildings"],
            f"{r['hh_done']} / {r['households']}",
            f"{r['pct_done']}%",
            r["revisit"],
            r["sick"],
        ]
        for r in s["rings"]
    ]
    age = ", ".join(f"{escape(k)}: {v}" for k, v in sorted(s["by_age_band"].items())) or "none"
    not_recorded = s["curve"]["cases_day_not_recorded"]
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>RingFence daily activity report · {escape(d["name"])} · day {s["today"]}</title>
<style>
body{{font:14px/1.45 system-ui,Segoe UI,Arial,sans-serif;color:#15171A;max-width:900px;margin:24px auto;padding:0 20px}}
h1{{font-size:22px;margin:0}} h2{{font-size:15px;margin:22px 0 6px;text-transform:uppercase;letter-spacing:.04em}}
.demo{{border:2px solid #E4570B;color:#9A3A07;padding:6px 10px;font-weight:600;margin:10px 0}}
.muted{{color:#5A5E64}} .kpis{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}}
.k{{border:1px solid #C9C3B5;padding:8px}} .l{{font-size:12px;color:#5A5E64}} .v{{font-size:20px;font-weight:600}}
table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{border-bottom:1px solid #DDD6C8;padding:4px 6px;text-align:left}}
.bar button,.bar a{{font:inherit;padding:6px 12px;border:1px solid #15171A;background:#fff;color:#15171A;text-decoration:none;margin-right:6px;cursor:pointer}}
@media print{{.bar{{display:none}} body{{margin:0}}}}
</style></head><body>
<div class="bar"><button onclick="print()">Print / Save as PDF</button><a href="/api/reports/cases.csv">Download cases (de-identified CSV: locations rounded to ~100 m; may still point to a home in dense areas)</a></div>
<h1>Cholera ring response · daily activity report</h1>
<div class="muted">RingFence activity only: not a ministry situation-report template (no cases by area or sex, no CFR, no dates of death).</div>
<div class="muted">{escape(place)} · response day {s["today"]} · generated {escape(s["generated_at"])} (UTC) by RingFence</div>
<div class="demo">{escape(s["data_label"])}</div>
<h2>Summary</h2><div class="kpis">{kpi_html}</div>
<p>{escape(plan_line)}</p>
<h2>Warnings</h2>{"".join(f"<p><b>{escape(w['title'])}</b>. {escape(w['detail'])} {escape(w['action'])}</p>" for w in s["warnings"]["items"]) or "<p>None.</p>"}
<p class="muted">{escape(s["warnings"]["note"])}</p>
<h2>Needs attention</h2>{"".join(f"<p>• {escape(x)}</p>" for x in open_items) or "<p>Nothing open.</p>"}
<h2>Cases and response by day</h2>{_table(["Day", "New cases", "Rings opened", "Households reached (est.)", "Cumulative coverage (est.)"], days)}
<p class="muted">Cases by day reported, not symptom onset. {f"{not_recorded} older case(s) have no recorded day and are not in this table. " if not_recorded else ""}Same-person duplicates and rejected reports are not counted ({s["cases_rejected"]} rejected).</p>
<h2>Rings</h2>{_table(["Ring", "State", "Buildings", "Households reached / est.", "Done", "Revisit", "Sick found"], ring_rows)}
<h2>Cases by age band</h2><p>{age}</p>
<h2>Limits of this report</h2>
<p class="muted">Household numbers are ESTIMATES from building footprint area (OpenStreetMap). RingFence records only
whether a report mentions a death; it does not record symptom onset, dates of death, lab results or outcomes, so no
case-fatality rate, attack rate or forecast is given. Doors to revisit: {dash["revisit"]}.
This is not a clinical record and contains no names or phone numbers.</p>
</body></html>"""


@router.get("/sitrep", response_class=HTMLResponse)
def sitrep(db=Depends(get_db), user=Depends(current_user)):
    return HTMLResponse(render_sitrep(sitrep_data(db, user["district_id"])))


@router.get("/cases.csv")
def cases_csv(db=Depends(get_db), user=Depends(current_user)):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    items = _counted_cases(db, user["district_id"])
    for c in items:
        w.writerow(map(_cell, [
            c["label"], c["reported_at"], "" if c["day_index"] is None else c["day_index"], c["status"],
            c["age_band"] or "",
            "" if c["lat"] is None else f"{c['lat']:.3f}", "" if c["lon"] is None else f"{c['lon']:.3f}",
            c["ring_label"] or "", c["dup_label"] or "", c["synthetic"],
        ]))  # fmt: skip
    log.info("export cases.csv: %d rows, district %s", len(items), user["district_id"])
    prefix = "DEMO-" if load_settings().mode == "demo" else ""
    return Response(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{prefix}ringfence-cases-{user["district_id"]}.csv"'
        },
    )
