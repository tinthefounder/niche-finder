"""Offline tests for the fixes of 2026-12-04 (close-variant dedupe, reversed spikes) and the S11 screen of green niches."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import time
from pathlib import Path

import yaml

from nichefinder import screen
from nichefinder.evidence import Evidence
from nichefinder.stages import s3_metrics, s11_screen_goal, s11_screen_report, s11_screen_trend, s11_screen_web
from nichefinder.workspace import Workspace


def series(base: int, months: int = 36, start=(2023, 11)) -> dict[str, int]:
    y, m = start
    out = {}
    for _ in range(months):
        out[f"{y}-{m:02d}"] = base
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


# ---- S3: close variants and reversed spikes ------------------------------------------------------------------

def test_close_variants_with_one_series_count_once():
    mon = series(1000)
    data = {"budgeting app": {"vol": 110000, "cpc": 11.1, "comp": 42, "monthly": mon},
            "budget app": {"vol": 110000, "cpc": 11.1, "comp": 42, "monthly": mon},
            "expense tracker": {"vol": 5000, "cpc": 3.0, "comp": 30, "monthly": series(50)}}
    items = [{"q": "budgeting app", "i": "category"}, {"q": "budget app", "i": "category"},
             {"q": "expense tracker", "i": "category"}]
    kept, dups = s3_metrics.dedupe_variants(items, data)
    assert [it["q"] for it in kept] == ["budgeting app", "expense tracker"] and dups == ["budgeting app = budget app"]
    cfg = yaml.safe_load(open(Path(s3_metrics.__file__).parents[1] / "examples/default/config/score.yaml", encoding="utf-8"))
    m = s3_metrics.niche_geo_metrics(cfg, dt.date(2026, 12, 3), items, data)
    assert m["demand_cat"] == 115000 and m["dup"] == "budgeting app = budget app"


def test_same_volume_with_a_different_history_is_not_a_duplicate():
    data = {"a app": {"vol": 1000, "cpc": 1.0, "comp": 10, "monthly": series(80)},
            "b app": {"vol": 1000, "cpc": 1.0, "comp": 10, "monthly": series(90)}}
    kept, dups = s3_metrics.dedupe_variants([{"q": "a app", "i": "category"}, {"q": "b app", "i": "category"}], data)
    assert len(kept) == 2 and dups == []


def test_reversal_flags_a_turned_spike_against_the_segment_and_ignores_controls():
    rows = [{"id": "spike", "side": "b2c", "tier": "A", "us_momentum": -0.67, "us_yoy": 0.9, "us_trend": "UP"},
            {"id": "avg", "side": "b2c", "tier": "A", "us_momentum": -0.27, "us_yoy": 0.5, "us_trend": "UP"},
            {"id": "calm", "side": "prosumer", "tier": "B", "us_momentum": -0.20, "us_yoy": 0.1, "us_trend": "FLAT"},
            {"id": "ctrl", "side": "b2c", "tier": "C", "us_momentum": 3.0, "us_yoy": 1.0, "us_trend": "UP"},
            {"id": "b2b", "side": "b2b-smb", "tier": "A", "us_momentum": -0.52, "us_yoy": 0.2, "us_trend": "UP"}]
    s3_metrics.reversal({"reversal_gap": 0.20}, rows, "us")
    by = {r["id"]: r for r in rows}
    assert round(by["avg"]["us_momentum_rel"], 2) == 0.0            # median of spike/avg/calm (the control left out)
    assert by["spike"]["us_reversed"] == 1 and by["spike"]["us_trend"] == "FLAT"
    assert by["avg"]["us_reversed"] == 0 and by["avg"]["us_trend"] == "UP"
    assert by["b2b"]["us_reversed"] == 0 and by["b2b"]["us_momentum_rel"] == 0.0   # its own segment


# ---- S11 pieces ------------------------------------------------------------------------------------------------

def test_combine_rules():
    cfg = screen.DEFAULTS
    assert screen.combine({"free_floor": "pass", "goal": "pass", "access": "pass", "trend": "borderline"}, cfg) == "pass"
    assert screen.combine({"free_floor": "pass", "goal": "borderline", "access": "pass", "trend": "unmeasured"}, cfg) == "borderline"
    assert screen.combine({"free_floor": "fail", "goal": "pass", "access": "pass", "trend": "pass"}, cfg) == "fail"
    assert screen.combine({}, cfg) == "borderline"


def test_trend_verdict_and_quarter_helpers():
    cfg = screen.DEFAULTS
    assert s11_screen_trend.verdict(-0.40, None, cfg)[0] == "fail"
    assert s11_screen_trend.verdict(-0.40, 0.30, cfg)[0] == "borderline"       # Trends contradicts Keyword Planner
    assert s11_screen_trend.verdict(0.05, -0.10, cfg)[0] == "pass"
    assert s11_screen_trend.verdict(0.05, -0.50, cfg)[0] == "borderline"
    assert s11_screen_trend.verdict(None, 0.1, cfg)[0] == "unmeasured"
    last3, prev3 = s11_screen_trend.quarter_months(series(10, 36, (2023, 11)))
    assert last3 == ["2026-08", "2026-09", "2026-10"] and prev3 == ["2025-08", "2025-09", "2025-10"]
    data = {"dates": ["2025-08-03", "2025-09-07", "2025-10-05", "2026-08-02", "2026-09-06", "2026-10-04"],
            "series": {"x": [10, 10, 10, 20, 20, 20], "weather": [50, 50, 50, 50, 50, 50]}}
    assert s11_screen_trend.quarter_ratio(data, "x", last3, prev3) == 1.0
    assert s11_screen_trend.quarter_ratio(data, "weather", last3, prev3) == 0.0
    assert s11_screen_trend.month_end("2026-02") == "2026-02-28" and s11_screen_trend.month_end("2026-12") == "2026-12-31"


def test_goal_math_and_verdicts():
    c = {"store_fee": 0.20, "annual_discount": 0.70, "install_to_paid": 0.03, "paid_lifetime_months": 8,
         "installs_per_rating_ios": 50, "android_multiplier": 2.0}
    assert s11_screen_goal.app_price({"min_monthly": "10", "min_yearly": "60"}, 0.7) == 7.0
    assert s11_screen_goal.app_price({"min_yearly": "24"}, 0.7) == 2.0
    assert s11_screen_goal.app_price({}, 0.7) is None
    t = s11_screen_goal.tier_math(5.0, 50000, c)                  # $4 net -> 12,500 payers -> 1,562.5 new a month
    assert round(t["payers"]) == 12500 and round(t["new_pm"], 1) == 1562.5 and round(t["ratings_pm"]) == 521
    new = s11_screen_goal.newcomers([{"name": "Old", "ratings": "9000", "release": "2020-01-01"},
                                     {"name": "Fast", "ratings": "6000", "release": "2025-12-03"},
                                     {"name": "Slow", "ratings": "300", "release": "2026-06-03"}], dt.date(2026, 12, 3), 24)
    assert [n for n, _ in new] == ["Fast", "Slow"] and round(new[0][1]) == 500
    cfg = screen.DEFAULTS
    row = {"ratings_pm_median": 400, "newcomers": 10, "fast_median": 0, "price_median": 6, "payers_median": 10000, "new_pm_median": 1250}
    assert s11_screen_goal.b2c_verdict(row, "B", cfg)[0] == "fail"
    assert s11_screen_goal.b2c_verdict({**row, "fast_median": 2}, "B", cfg)[0] == "borderline"
    assert s11_screen_goal.b2c_verdict({**row, "fast_median": 3}, "B", cfg)[0] == "pass"
    assert s11_screen_goal.b2c_verdict({**row, "fast_median": 5}, "C", cfg)[0] == "fail"
    assert [s11_screen_goal.b2b_verdict(g)[0] for g in ("A", "B", "B-", "C", "")] == ["pass", "borderline", "fail", "fail", "unmeasured"]


def test_web_validate_keeps_only_cited_items_and_caps_levels():
    r = {"core_jobs": [{"job": "log sets", "free": [{"who": "Hevy", "kind": "leader_free_tier", "what": "unlimited logging", "source": 2},
                                                    {"who": "Ghost", "kind": "platform", "what": "made up", "source": 9}],
                        "paid": [{"who": "Fitbod", "price": "$12.99", "what": "plans", "source": "L1"}]}],
         "free_floor": 2, "access": [{"resource": "HealthKit", "owner": "Apple", "status": "open", "source": 1}],
         "app_store": {"risk": "saturated", "note": "x"}, "access_risk": 2}
    v = s11_screen_web.validate(r, n_web=3, n_local=1)
    assert v["n_free_cited"] == 1 and v["free_floor"] == 2 and v["core_jobs"][0]["paid"][0]["source"] == "L1"
    assert v["app_store"]["risk"] == "none"                       # uncited store risk dropped
    assert v["access_risk"] == 0                                  # nothing paid, restricted or closed was cited
    v = s11_screen_web.validate({"core_jobs": [{"job": "x", "free": [{"who": "A", "kind": "chatbot", "source": 7}]}],
                                 "free_floor": 2, "access": [{"resource": "sold prices", "status": "closed", "source": "L1"}],
                                 "access_risk": 2}, n_web=3, n_local=1)
    assert v["free_floor"] == 0 and v["access_risk"] == 2         # an uncited free item cannot make a free floor
    assert s11_screen_web.validate(None, 0, 0)["free_floor"] is None


def test_page_text_and_excerpt():
    raw = ("<html><script>var x = 'free free free';</script><nav>Home About Pricing Blog Careers Contact Us Login</nav>"
           "<p>Our company was founded many years ago by people who love lifting heavy things.</p>"
           "<p>The free plan includes unlimited workouts; Pro costs $2.99 per month with a 7-day trial.</p></html>")
    text = s11_screen_web.html_text(raw)
    assert "var x" not in text and "Home About" not in text and "$2.99" in text
    short = s11_screen_web.excerpt(text, 100)
    assert "$2.99" in short and "founded" not in short


# ---- S11 report end to end and the passport freshness rule -------------------------------------------------------

def make_ws(tmp_path: Path) -> Workspace:
    (tmp_path / "nf.yaml").write_text(yaml.safe_dump({"markets": ["us"], "as_of": "2026-12-03"}), encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "queries").mkdir()
    (tmp_path / "niches.yaml").write_text(yaml.safe_dump([
        {"id": "gym-log", "name": "Gym log", "who": "lifters", "task": "log sets", "product": "app", "geo": "global",
         "side": "b2c", "tier": "A"},
        {"id": "ctrl-x", "name": "Control", "who": "x", "task": "x", "product": "x", "geo": "global", "side": "b2c", "tier": "C"},
        {"id": "meh", "name": "Meh", "who": "x", "task": "x", "product": "x", "geo": "global", "side": "b2c", "tier": "B"}]),
        encoding="utf-8")
    ws = Workspace(tmp_path)
    out = ws.out("")
    out.mkdir(parents=True, exist_ok=True)

    def w(name, rows):
        with open(ws.out(name), "w", newline="", encoding="utf-8") as fh:
            wr = csv.DictWriter(fh, fieldnames=list(rows[0]))
            wr.writeheader()
            wr.writerows(rows)
    w("score_final.csv", [{"niche_id": "gym-log", "tier": "A", "side": "b2c", "score": "79.7", "verdict": "green"},
                          {"niche_id": "ctrl-x", "tier": "C", "side": "b2c", "score": "75", "verdict": "green"},
                          {"niche_id": "meh", "tier": "B", "side": "b2c", "score": "60", "verdict": "yellow"}])
    time.sleep(0.05)
    w("screen_trend.csv", [{"niche_id": "gym-log", "verdict": "borderline", "reason": "KP -0% vs segment"},
                           {"niche_id": "ctrl-x", "verdict": "pass", "reason": "ok"}])
    w("screen_goal.csv", [{"niche_id": "gym-log", "verdict": "borderline", "reason": "2 of 16 newcomers"},
                          {"niche_id": "ctrl-x", "verdict": "pass", "reason": "ok"}])
    w("screen_web.csv", [{"niche_id": "gym-log", "free_floor": "2", "access": "0", "free_reason": "Hevy logs free",
                          "access_reason": "nothing closed", "flags": "P:recheck", "platform_risk": "1", "manual": ""},
                         {"niche_id": "ctrl-x", "free_floor": "0", "access": "1", "free_reason": "", "access_reason": "",
                          "flags": "", "platform_risk": "", "manual": ""}])
    return ws


def test_screen_report_combines_filters_for_green_niches_only(tmp_path):
    ws = make_ws(tmp_path)
    s11_screen_report.run(ws, argparse.Namespace())
    rows = {r["niche_id"]: r for r in csv.DictReader(open(ws.out("screen.csv"), encoding="utf-8"))}
    assert set(rows) == {"gym-log", "ctrl-x"}                           # yellow niches are not screened
    assert rows["gym-log"]["screen"] == "fail" and rows["gym-log"]["free_floor"] == "fail"
    assert rows["ctrl-x"]["screen"] == "pass" and rows["ctrl-x"]["access"] == "borderline"
    md = ws.report("S11-screen.md").read_text(encoding="utf-8")
    assert "Draft thresholds" not in md and "P:recheck" in md and "gym-log" in md   # the defaults are the fixed values
    ev = Evidence(ws)
    assert ev.screen_verdict("gym-log")[0] == "🔴 fail" and ev.screen_lines("gym-log")[0].startswith("## Screen")
    (tmp_path / "config" / "screen.yaml").write_text(yaml.safe_dump({"status": "draft"}), encoding="utf-8")
    s11_screen_report.run(ws, argparse.Namespace())
    assert "Draft thresholds" in ws.report("S11-screen.md").read_text(encoding="utf-8")


def test_screen_report_reads_the_web_details(tmp_path):
    ws = make_ws(tmp_path)
    ws.out("screen_web.jsonl").write_text(
        '{"niche_id": "gym-log", "queries": ["hevy free plan"], "sources": [{"url": "https://help.hevyapp.com"}]}\n\n',
        encoding="utf-8")
    s11_screen_report.run(ws, argparse.Namespace())
    md = ws.report("S11-screen.md").read_text(encoding="utf-8")
    assert "Searches: hevy free plan. Sources read: 1" in md


def test_passports_skip_a_screen_older_than_the_score(tmp_path):
    ws = make_ws(tmp_path)
    s11_screen_report.run(ws, argparse.Namespace())
    later = time.time() + 5
    os.utime(ws.out("score_final.csv"), (later, later))                # a new score after the old screen
    ev = Evidence(ws)
    assert ev.screen == {} and ev.screen_summary("gym-log") == []


def test_controls_can_be_left_out(tmp_path):
    ws = make_ws(tmp_path)
    (tmp_path / "config" / "screen.yaml").write_text(yaml.safe_dump({"include_controls": False}), encoding="utf-8")
    assert screen.green_ids(ws, screen.config(ws)) == ["gym-log"]
