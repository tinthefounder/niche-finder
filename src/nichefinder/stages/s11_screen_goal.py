"""S11 screen, F2: does the goal close at the price the job actually sells for?

The path-to-goal grade (s6_ceiling) prices a niche at the median monthly price of its leaders and asks what share of the
niche's payers the goal needs. It does not ask how many NEW payers a month that takes, nor whether anyone new has grown
that fast: in the run of 2026-12-03 a workout log was priced like Fitbod ($12.99) while a log sells for $24 a year, and
the goal needed more new payers a month than all newcomers of the niche gathered together.

B2C / prosumer niches (App Store data):
  - price tiers from the apps with at least `goal.min_ratings_price` ratings (pricing_b2c.csv): an app's monthly price
    times `annual_discount`, or its yearly price / 12 when it sells no monthly plan (config/ceiling.yaml, as s6_ceiling);
    `floor` is the cheapest paid app, `median` the median one;
  - at each tier: payers = goal revenue / (price x (1 - store_fee)); new payers a month = payers / paid_lifetime_months;
    the App Store ratings a month one app needs to bring that many = new payers / (installs_per_rating_ios x
    android_multiplier x install_to_paid), the same multipliers as the niche-size proxy;
  - newcomers: relevant App Store US apps released within `goal.newcomer_months`; their pace is ratings / months live.
  Verdict: fail when the path-to-goal grade is C or no newcomer reached the pace the median price needs; pass when at
  least `goal.pass_min_newcomers` did; borderline in between; unmeasured without App Store data.
B2B niches: newcomer pace is not observable (directories carry no release dates), so the verdict follows the
path-to-goal grade: A pass, B borderline, B- and C fail.

Niches: every green niche (screen.green_ids). Output: data/out/screen_goal.csv.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import statistics

from nichefinder import niches as nf_niches, screen
from nichefinder.workspace import Workspace

SUMMARY = "S11 screen F2: payers and new payers a month the goal needs at real prices vs how fast newcomers grew"
KEYS: tuple[str, ...] = ()
NEEDS: tuple[str, ...] = ()

COLS = ["niche_id", "side", "grade", "goal_revenue", "price_floor", "price_floor_app", "price_median", "n_priced",
        "payers_floor", "payers_median", "new_pm_floor", "new_pm_median", "ratings_pm_floor", "ratings_pm_median",
        "newcomers", "fast_floor", "fast_median", "fastest", "fastest_pm", "verdict", "reason"]


def app_price(r: dict, annual_discount: float):
    """Monthly price a subscriber pays on average: monthly x annual_discount, else yearly / 12, else weekly-based."""
    m, y, w = screen.f(r.get("min_monthly")), screen.f(r.get("min_yearly")), screen.f(r.get("min_weekly"))
    if m:
        return m * annual_discount
    if y:
        return y / 12
    if w:
        return w * 52 / 12 * annual_discount
    return None


def tier_math(price: float, revenue: float, c: dict) -> dict:
    payers = revenue / (price * (1 - float(c["store_fee"])))
    new_pm = payers / float(c["paid_lifetime_months"])
    per_rating = float(c["installs_per_rating_ios"]) * float(c["android_multiplier"]) * float(c["install_to_paid"])
    return {"payers": payers, "new_pm": new_pm, "ratings_pm": new_pm / per_rating}


def newcomers(apps: list[dict], today: dt.date, months: int) -> list[tuple[str, float]]:
    """(name, ratings a month) of relevant apps released within `months` of today, fastest first."""
    out = []
    for a in apps:
        try:
            rel = dt.date.fromisoformat(str(a.get("release") or "")[:10])
        except ValueError:
            continue
        live = (today - rel).days / 30.44
        if 0 <= live <= months:
            out.append((a["name"], float(a.get("ratings") or 0) / max(1.0, live)))
    return sorted(out, key=lambda x: -x[1])


def b2b_verdict(grade: str) -> tuple[str, str]:
    g = (grade or "").strip()
    v = {"A": "pass", "B": "borderline", "B-": "fail", "C": "fail"}.get(g, "unmeasured")
    return v, (f"B2B: newcomer pace is not observable; path-to-goal grade {g}" if g else "B2B: no path-to-goal grade")


def b2c_verdict(row: dict, grade: str, cfg: dict) -> tuple[str, str]:
    if (grade or "").strip() == "C":
        return "fail", "path-to-goal grade C: the goal needs leading the niche"
    if row.get("ratings_pm_median") is None:
        return "unmeasured", "no App Store prices"
    if not row.get("newcomers"):
        return "unmeasured", "no App Store newcomers in the window"
    need, n = row["ratings_pm_median"], row["fast_median"]
    txt = (f"at the median price ${row['price_median']:.2f}/month the goal needs {row['payers_median']:,.0f} payers and "
           f"{row['new_pm_median']:,.0f} new a month, an app growing {need:,.0f} ratings a month; "
           f"{n} of {row['newcomers']} newcomers did")
    if n >= int(cfg["goal"]["pass_min_newcomers"]):
        return "pass", txt
    return ("borderline" if n >= 1 else "fail"), txt


def run(ws: Workspace, args: argparse.Namespace) -> None:
    cfg = screen.config(ws)
    ids = screen.green_ids(ws, cfg)
    ceil = (ws.load_config("ceiling.yaml", {}) or {}).get("b2c") or {}
    c = {"store_fee": 0.20, "annual_discount": 0.70, "install_to_paid": 0.03, "paid_lifetime_months": 8,
         "installs_per_rating_ios": 50, "android_multiplier": 2.0, **ceil}
    revenue = screen.goal_revenue(ws)
    score = screen.read_rows(ws.out("score_final.csv"))
    ptg = screen.read_rows(ws.out("path_to_goal.csv"))
    prices, apps = {}, {}
    if ws.out("pricing_b2c.csv").is_file():
        for r in csv.DictReader(open(ws.out("pricing_b2c.csv"), encoding="utf-8")):
            prices.setdefault(r["niche_id"], []).append(r)
    if ws.out("appstore_apps.csv").is_file():
        for r in csv.DictReader(open(ws.out("appstore_apps.csv"), encoding="utf-8")):
            if r.get("store") == "us" and r.get("relevant") == "1":
                apps.setdefault(r["niche_id"], []).append(r)
    rows = []
    for nid in ids:
        s, pg = score.get(nid) or {}, ptg.get(nid) or {}
        side, grade = s.get("side", ""), pg.get("grade", "")
        row = {"niche_id": nid, "side": side, "grade": grade, "goal_revenue": round(revenue)}
        if side in nf_niches.B2C_SIDES:
            min_r = float(cfg["goal"]["min_ratings_price"])
            priced = [(r["name"], app_price(r, float(c["annual_discount"]))) for r in prices.get(nid, [])
                      if float(r.get("ratings") or 0) >= min_r]
            priced = [(n, p) for n, p in priced if p]
            row["n_priced"] = len(priced)
            if priced:
                floor = min(priced, key=lambda x: x[1])
                row["price_floor"], row["price_floor_app"] = floor[1], floor[0]
                row["price_median"] = statistics.median(p for _, p in priced)
                for tier in ("floor", "median"):
                    t = tier_math(row[f"price_{tier}"], revenue, c)
                    row[f"payers_{tier}"], row[f"new_pm_{tier}"], row[f"ratings_pm_{tier}"] = t["payers"], t["new_pm"], t["ratings_pm"]
            new = newcomers(apps.get(nid, []), ws.today, int(cfg["goal"]["newcomer_months"]))
            row["newcomers"] = len(new)
            if new:
                row["fastest"], row["fastest_pm"] = new[0][0], new[0][1]
            for tier in ("floor", "median"):
                need = row.get(f"ratings_pm_{tier}")
                row[f"fast_{tier}"] = sum(1 for _, pace in new if need is not None and pace >= need)
            row["verdict"], row["reason"] = b2c_verdict(row, grade, cfg)
        else:
            row["verdict"], row["reason"] = b2b_verdict(grade)
        rows.append(row)
        print(f"  {nid:36} {side:9} grade {grade or '-':2}  -> {row['verdict']:10} {row['reason'][:110]}")
    screen.write_rows(ws.out("screen_goal.csv"), rows, COLS)
    print("->", ws.out("screen_goal.csv"))
