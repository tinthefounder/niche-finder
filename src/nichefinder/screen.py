"""S11 screening of green niches: the manual kill-filters of 2026-12-04, run automatically after the last stage.

The run of 2026-12-03 made six B2C niches green; a manual check then found that none survived as scored: a platform or a
leader gave the core job away (eBay's free card scanner, the free logs of Hevy and Strong, ChatGPT's bank connection),
the goal did not close at the price the job actually sells for, the data the product needs was closed (sold card
prices), and the 12-month growth was a spike that had already turned. These four checks now run on every green niche:

  free_floor  F1  is the core job given away free by a platform, a leader's free tier, open source or a chatbot?
                  (s11_screen_web: Google results read by the LLM, with the AI substitute probe and s5_oss as evidence)
  goal        F2  the payers and new payers per month the goal needs at the prices competitors charge, against how fast
                  the newcomers of the last 24 months actually grew (s11_screen_goal)
  access      F3  the data, content, licences and store rules the product depends on (s11_screen_web)
  trend       F4  Keyword Planner momentum against the segment median, and Google Trends for the same quarter with the
                  anchor and a reference query in one request (s11_screen_trend)

Each filter gives pass / borderline / fail / unmeasured; the screen verdict (s11_screen_report) is fail when any filter
fails, pass when none fails and at most `verdict.pass_max_borderline` are borderline or unmeasured, else borderline.
Thresholds live in config/screen.yaml; the owner fixed them on 2026-12-04 (`status: fixed`). The screen never
changes the S6 verdict: passports and the leaderboard show it next to it (methodology section 12).
"""
from __future__ import annotations

import copy
import csv
from pathlib import Path

from nichefinder import niches as nf_niches
from nichefinder.workspace import Workspace

FILTERS = ("free_floor", "goal", "access", "trend")
TITLES = {"free_floor": "F1 free floor", "goal": "F2 goal at the real price", "access": "F3 access",
          "trend": "F4 last quarter"}
MARK = {"pass": "🟢 pass", "borderline": "🟡 borderline", "fail": "🔴 fail", "unmeasured": "⚪ unmeasured"}

DEFAULTS = {
    "status": "fixed",   # thresholds fixed by the owner on 2026-12-04
    "include_controls": True,
    "verdict": {"pass_max_borderline": 1},
    "trend": {"kp_gap": 0.20, "gt_drop": 0.20, "reference_query": "weather", "pause_seconds": 12, "request_delay": 2.0},
    "goal": {"min_ratings_price": 1000, "newcomer_months": 24, "pass_min_newcomers": 3},
    "web": {"max_queries": 6, "pages_per_query": 2, "page_chars": 4000,
            "skip_domains": ["reddit.com", "youtube.com", "facebook.com", "instagram.com", "tiktok.com", "x.com",
                             "twitter.com", "linkedin.com", "quora.com", "pinterest.com"]},
    "app_store_saturated": ["fart", "burp", "flashlight", "fortune telling", "dating", "drinking games", "Kama Sutra"],
}


def config(ws: Workspace) -> dict:
    """config/screen.yaml over DEFAULTS (one level deep for the sections)."""
    cfg = copy.deepcopy(DEFAULTS)
    for k, v in (ws.load_config("screen.yaml", {}) or {}).items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v
    return cfg


def read_rows(path: Path, key: str = "niche_id") -> dict[str, dict]:
    if not path.is_file():
        return {}
    return {r[key]: r for r in csv.DictReader(open(path, encoding="utf-8"))}


def write_rows(path: Path, rows: list[dict], cols: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else (round(r[k], 4) if isinstance(r[k], float) else r[k])) for k in cols})


def green_ids(ws: Workspace, cfg: dict) -> list[str]:
    """Niches with a green S6 verdict (score_final.csv), in score order; control niches only with include_controls."""
    path = ws.out("score_final.csv")
    if not path.is_file():
        raise SystemExit(f"{path} not found - run s6_score first")
    scope = nf_niches.scope_ids(ws)
    rows = [r for r in csv.DictReader(open(path, encoding="utf-8")) if r["verdict"] == "green"
            and (scope is None or r["niche_id"] in scope) and (cfg.get("include_controls") or r["tier"] != "C")]
    return [r["niche_id"] for r in sorted(rows, key=lambda r: -float(r["score"] or 0))]


def level_verdict(level) -> str:
    """0 / 1 / 2 risk level -> pass / borderline / fail; anything else -> unmeasured."""
    return {0: "pass", 1: "borderline", 2: "fail"}.get(level if isinstance(level, int) else None, "unmeasured")


def combine(verdicts: dict[str, str], cfg: dict) -> str:
    vals = [verdicts.get(k) or "unmeasured" for k in FILTERS]
    if "fail" in vals:
        return "fail"
    soft = sum(v in ("borderline", "unmeasured") for v in vals)
    return "pass" if soft <= int(cfg["verdict"]["pass_max_borderline"]) else "borderline"


def goal_revenue(ws: Workspace) -> float:
    """Revenue per month for the low goal in nf.yaml, in USD (as s6_ceiling): net profit / units per USD / net margin."""
    g = ws.setting("goal", {}) or {}
    return float(g.get("net_month_low", 60000)) / float(g.get("units_per_usd", 1.0)) / float(g.get("net_margin", 0.40))


def f(v, d=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d
