"""S11 screen report: the four filters of every green niche in one verdict, a table and a section per niche.

Reads screen_trend.csv (F4), screen_goal.csv (F2) and screen_web.csv / screen_web.jsonl (F1, F3); a missing file leaves
its filters unmeasured. Verdict (nichefinder/screen.py): fail when any filter fails; pass when none fails and at most
`verdict.pass_max_borderline` are borderline or unmeasured; else borderline. The thresholds (config/screen.yaml) were
fixed by the owner on 2026-12-04; a workspace that sets `status: draft` gets a draft banner. The screen never changes the
S6 verdict.

Output: data/out/screen.csv (one row per green niche), reports/S11-screen.md.
"""
from __future__ import annotations

import argparse
import json

from nichefinder import niches as nf_niches, screen
from nichefinder.workspace import Workspace

SUMMARY = "S11 screen report: the four kill-filters of each green niche in one verdict (never changes the S6 verdict)"
KEYS: tuple[str, ...] = ()
NEEDS: tuple[str, ...] = ()

COLS = ["niche_id", "tier", "side", "score", "s6_verdict", "screen", "free_floor", "goal", "access", "trend",
        "free_floor_why", "goal_why", "access_why", "trend_why", "flags", "status"]


def _pct(v) -> str:
    x = screen.f(v)
    return "—" if x is None else f"{x:+.0%}"


def _num(v, fmt="{:,.0f}") -> str:
    x = screen.f(v)
    return "—" if x is None else fmt.format(x)


def build(ws: Workspace, cfg: dict) -> list[dict]:
    score = screen.read_rows(ws.out("score_final.csv"))
    trend = screen.read_rows(ws.out("screen_trend.csv"))
    goal = screen.read_rows(ws.out("screen_goal.csv"))
    web = screen.read_rows(ws.out("screen_web.csv"))
    rows = []
    for nid in screen.green_ids(ws, cfg):
        s, t, g, w = score[nid], trend.get(nid) or {}, goal.get(nid) or {}, web.get(nid) or {}
        lvl = lambda v: screen.level_verdict(int(v)) if str(v).strip() in ("0", "1", "2") else "unmeasured"  # noqa: E731
        v = {"free_floor": lvl(w.get("free_floor")) if w else "unmeasured", "goal": g.get("verdict") or "unmeasured",
             "access": lvl(w.get("access")) if w else "unmeasured", "trend": t.get("verdict") or "unmeasured"}
        rows.append({"niche_id": nid, "tier": s["tier"], "side": s["side"], "score": s["score"], "s6_verdict": s["verdict"],
                     "screen": screen.combine(v, cfg), **v,
                     "free_floor_why": (w.get("free_reason") or "") + (f" Manual: {w['manual']}." if w.get("manual") else ""),
                     "goal_why": g.get("reason") or "", "access_why": w.get("access_reason") or "",
                     "trend_why": t.get("reason") or "", "flags": w.get("flags") or "", "status": cfg.get("status", "")})
    return rows


def details(ws: Workspace) -> dict[str, dict]:
    path = ws.out("screen_web.jsonl")
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as fh:
        docs = [json.loads(line) for line in fh if line.strip()]
    return {d["niche_id"]: d for d in docs}


def report(ws: Workspace, cfg: dict, rows: list[dict]) -> str:
    names = nf_niches.niche_names(ws)
    trend = screen.read_rows(ws.out("screen_trend.csv"))
    goal = screen.read_rows(ws.out("screen_goal.csv"))
    web = screen.read_rows(ws.out("screen_web.csv"))
    det = details(ws)
    mk = screen.MARK
    count = {k: sum(1 for r in rows if r["screen"] == k) for k in ("pass", "borderline", "fail")}
    L = ["# S11: screening of the green niches", "",
         f"Run {ws.today}. {len(rows)} green niches; screen: {count['pass']} pass, {count['borderline']} borderline, "
         f"{count['fail']} fail. The four kill-filters of the manual check of 2026-12-04, run on every niche the score made "
         "green; the screen never changes the S6 verdict (methodology section 12).", ""]
    if str(cfg.get("status", "")) == "draft":
        L += ["> **Draft thresholds** (`config/screen.yaml`): read the verdicts as a guide until the owner fixes them.", ""]
    L += ["- **F1 free floor**: is the core job given away free by a platform, a leader's free tier, open source or a "
          "chatbot (Google results read by the LLM; every item cites its source).",
          "- **F2 goal at the real price**: payers and new payers a month the goal needs at the prices competitors charge, "
          "against how fast the newcomers of the last 24 months grew (B2B: the path-to-goal grade).",
          "- **F3 access**: data, content, licences and store rules the product depends on.",
          "- **F4 last quarter**: Keyword Planner momentum against the segment median and Google Trends for the same "
          "quarter, anchor against a reference query in one request.", "",
          "Screen: fail when a filter fails; pass when none fails and at most "
          f"{cfg['verdict']['pass_max_borderline']} is borderline or unmeasured; else borderline.", "",
          "| Niche | Tier | S6 | Screen | F1 free floor | F2 goal | F3 access | F4 last quarter | Flags |",
          "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        L.append(f"| [{r['niche_id']}](passports/{r['niche_id']}.md) | {r['tier']} | {r['s6_verdict']} {r['score']} | "
                 f"**{mk[r['screen']]}** | {mk[r['free_floor']]} | {mk[r['goal']]} | {mk[r['access']]} | {mk[r['trend']]} | "
                 f"{r['flags'] or ''} |")
    for r in rows:
        nid = r["niche_id"]
        t, g, w, d = trend.get(nid) or {}, goal.get(nid) or {}, web.get(nid) or {}, det.get(nid) or {}
        L += ["", f"## {names.get(nid, nid)} (`{nid}`): {mk[r['screen']]}", ""]
        L.append(f"**F1 free floor: {mk[r['free_floor']]}.** {r['free_floor_why'] or '—'}")
        if w.get("free_items"):
            L += ["", "Free substitutes found: " + w["free_items"].replace(" | ", "; ") + "."]
        L += ["", f"**F2 goal at the real price: {mk[r['goal']]}.** {r['goal_why'] or '—'}"]
        if g.get("price_floor"):
            L += ["", f"Price tiers (monthly, before store fees): cheapest paid app ${_num(g['price_floor'], '{:.2f}')} "
                      f"({g.get('price_floor_app', '')}), median ${_num(g['price_median'], '{:.2f}')} over {g.get('n_priced')} apps. "
                      f"Goal revenue ${_num(g['goal_revenue'])}/month: at the cheapest price {_num(g['payers_floor'])} payers and "
                      f"{_num(g['new_pm_floor'])} new a month ({_num(g['ratings_pm_floor'])} ratings a month; newcomers that "
                      f"fast: {g.get('fast_floor') or 0}); at the median {_num(g['payers_median'])} payers and "
                      f"{_num(g['new_pm_median'])} new a month ({_num(g['ratings_pm_median'])} ratings a month; newcomers "
                      f"that fast: {g.get('fast_median') or 0} of {g.get('newcomers') or 0})."
                      + (f" Fastest newcomer: {g['fastest']} ({_num(g['fastest_pm'])} ratings a month)." if g.get("fastest") else "")
                      + " Multipliers: `config/ceiling.yaml`."]
        L += ["", f"**F3 access: {mk[r['access']]}.** {r['access_why'] or '—'}"]
        if w.get("access_items"):
            L += ["", "Dependencies found: " + w["access_items"].replace(" | ", "; ") + "."]
        L += ["", f"**F4 last quarter: {mk[r['trend']]}.** {r['trend_why'] or '—'}"]
        if t:
            L += ["", f"Keyword Planner, category queries, {t.get('quarter') or '—'}: {_num(t.get('kp_last3'))} vs "
                      f"{_num(t.get('kp_prev3'))} a year earlier ({_pct(t.get('kp_momentum'))}); segment median "
                      f"{_pct(t.get('kp_segment_median'))}." + (" Flag Q:reversed." if t.get("kp_reversed") == "1" else "")
                      + (f" Google Trends, \"{t['gt_anchor']}\" against \"{t['gt_reference']}\": anchor {_pct(t.get('gt_anchor_ratio'))}, "
                         f"reference {_pct(t.get('gt_reference_ratio'))}." if t.get("gt_status") == "ok" else
                         f" Google Trends: {t.get('gt_status') or 'NA'}.")]
        if "P:recheck" in (r["flags"] or ""):
            L += ["", f"**P:recheck**: the free floor found is above the manual platform risk ({w.get('platform_risk')}); "
                      "update the G3 call in `config/overrides.yaml` with a written reason, or record the screen's levels "
                      "there (`screen:` block)."]
        srcs = d.get("sources") or []
        if srcs:
            L += ["", f"Searches: {'; '.join(d.get('queries') or [])}. Sources read: {len(srcs)} (`data/out/screen_web.jsonl`)."]
    return "\n".join(L) + "\n"


def run(ws: Workspace, args: argparse.Namespace) -> None:
    cfg = screen.config(ws)
    rows = build(ws, cfg)
    screen.write_rows(ws.out("screen.csv"), rows, COLS)
    path = ws.report("S11-screen.md")
    path.write_text(report(ws, cfg, rows), encoding="utf-8")
    for r in rows:
        print(f"  {r['niche_id']:36} {r['s6_verdict']:6} {r['score']:>5}  screen {r['screen']:10} "
              + " ".join(f"{k}={r[k]}" for k in screen.FILTERS))
    print("->", ws.out("screen.csv"), "and", path)
