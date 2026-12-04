"""S11 screen, F4: is the growth of a green niche real in the last quarter?

Keyword Planner moves whole catalogs at once (Aug-Oct 2026: 140 of 167 niches below the same quarter a year earlier,
median -37%), and the 12-month window of the score counted spikes that had already turned. Two readings of the same
quarter decide the filter:
  - Keyword Planner: `momentum` (last 3 months of the niche's category queries vs the same 3 a year earlier, s3_metrics)
    minus the median momentum of its segment (`momentum_rel`, control niches left out);
  - Google Trends: the niche's English anchor and a large steady reference query (`trend.reference_query`) in ONE request
    for the US, so the two share a scale; the anchor's quarter-on-quarter ratio divided by the reference's. Methodology
    section 6 trusts Trends after the clean window only for relative scale inside one request, which this is.
Verdict: fail when Keyword Planner trails the segment by more than `trend.kp_gap` and Trends does not show the anchor
gaining on the reference; pass when Keyword Planner is at or above the segment median and Trends does not show the anchor
losing more than `trend.gt_drop`; otherwise borderline; unmeasured without Keyword Planner momentum. Without trendspy the
Trends half is NA and Keyword Planner decides alone.
Google Trends rate-limits by IP: a 429 that survives one retry stops live Trends calls for the rest of the run (those
niches read the cache or stay NA, `gt_status` "not fetched"); running the stage again later fills them from where it stopped.

Niches: every green niche (screen.green_ids). Cache: data/cache/screen_trends/. Output: data/out/screen_trend.csv.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import statistics
import sys
import time

from nichefinder import niches as nf_niches, screen
from nichefinder.stages import s3_metrics
from nichefinder.workspace import Workspace

SUMMARY = "S11 screen F4: last quarter of each green niche against its segment (Keyword Planner) and a reference (Trends)"
KEYS: tuple[str, ...] = ()
NEEDS: tuple[str, ...] = ()   # trendspy is optional here: without it the Trends half is NA

COLS = ["niche_id", "quarter", "kp_last3", "kp_prev3", "kp_momentum", "kp_segment_median", "kp_rel", "kp_reversed",
        "gt_anchor", "gt_reference", "gt_anchor_ratio", "gt_reference_ratio", "gt_rel", "gt_status", "verdict", "reason"]


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--no-trends", action="store_true", help="skip Google Trends (Keyword Planner only)")


def quarter_months(monthly: dict[str, int]) -> tuple[list[str], list[str]]:
    """The last 3 months present in a Keyword Planner series and the same 3 months a year earlier."""
    months = sorted(m for m, v in monthly.items())
    if len(months) < 15:
        return [], []
    last3 = months[-3:]
    prev3 = [f"{int(m[:4]) - 1}{m[4:]}" for m in last3]
    return last3, prev3


def kp_series(ws: Workspace, items: list[dict], dfs: dict) -> dict[str, int]:
    """Monthly sum over the niche's category queries, close variants counted once (as s3_metrics)."""
    kept, _ = s3_metrics.dedupe_variants(items, dfs)
    out: dict[str, int] = {}
    for it in kept:
        if it["i"] != "category":
            continue
        for mo, v in ((dfs.get(it["q"].lower()) or {}).get("monthly") or {}).items():
            out[mo] = out.get(mo, 0) + int(v or 0)
    return out


def month_end(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:7])
    nxt = (y + (mo == 12), 1 if mo == 12 else mo + 1)
    return str(dt.date(nxt[0], nxt[1], 1) - dt.timedelta(days=1))


class RateLimited(Exception):
    """Google Trends still answers 429 after a retry: the rest of the run reads the cache only."""


def gt_fetch(tr, cache, words: list[str], timeframe: str, geo: str, pause: float, live: bool = True):
    """One Trends request for `words` (one shared scale), cached. live=False: cache only (after a rate limit)."""
    key = hashlib.sha1(f"{geo}|{timeframe}|{'|'.join(words)}".encode()).hexdigest()
    path = cache / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    if not live or tr is None:
        return None
    for attempt in range(2):
        try:
            df = tr.interest_over_time(words, timeframe=timeframe, geo=geo)
            data = {"dates": [str(d)[:10] for d in df.index.tolist()],
                    "series": {w: [int(x) for x in df[w].tolist()] for w in words if w in df.columns}}
            path.write_text(json.dumps(data), encoding="utf-8")
            time.sleep(pause)
            return data
        except Exception as e:  # noqa: BLE001 - rate limits and parse errors: one retry, then NA
            sys.stderr.write(f"  trends retry {attempt + 1} {words}: {type(e).__name__} {str(e)[:80]}\n")
            if "429" in str(e) and attempt == 1:
                raise RateLimited(str(e)[:120]) from e
            time.sleep(60)
    return None


def quarter_ratio(data: dict, word: str, last3: list[str], prev3: list[str]):
    """Mean of the word's points in the last quarter over the year-earlier quarter, minus 1; None without both."""
    vals = (data or {}).get("series", {}).get(word)
    if not vals:
        return None
    by: dict[str, list[int]] = {}
    for d, v in zip(data["dates"], vals):
        by.setdefault(d[:7], []).append(v)
    a = [x for m in last3 for x in by.get(m, [])]
    b = [x for m in prev3 for x in by.get(m, [])]
    if not a or not b or statistics.mean(b) == 0:
        return None
    return statistics.mean(a) / statistics.mean(b) - 1


def verdict(kp_rel, gt_rel, cfg: dict) -> tuple[str, str]:
    t = cfg["trend"]
    if kp_rel is None:
        return "unmeasured", "no Keyword Planner momentum for the niche"
    gap, drop = float(t["kp_gap"]), float(t["gt_drop"])
    kp_txt = f"Keyword Planner {kp_rel:+.0%} against the segment median"
    gt_txt = "Trends NA" if gt_rel is None else f"Trends anchor {gt_rel:+.0%} against the reference"
    if kp_rel < -gap and (gt_rel is None or gt_rel < 0):
        return "fail", f"{kp_txt} (trails by more than {gap:.0%}); {gt_txt}: growth not confirmed"
    if kp_rel >= 0 and (gt_rel is None or gt_rel >= -drop):
        return "pass", f"{kp_txt}; {gt_txt}"
    return "borderline", f"{kp_txt}; {gt_txt}"


def run(ws: Workspace, args: argparse.Namespace) -> None:
    cfg = screen.config(ws)
    ids = screen.green_ids(ws, cfg)
    if not ids:
        print("no green niches - nothing to screen")
        screen.write_rows(ws.out("screen_trend.csv"), [], COLS)
        return
    quick = screen.read_rows(ws.out("metrics_quick.csv"), "id")
    queries = nf_niches.load_queries(ws)
    dfs = s3_metrics.load_dfs(ws, "us")
    tr = None
    if not getattr(args, "no_trends", False):
        try:
            from trendspy import Trends
            tr = Trends(request_delay=float(cfg["trend"].get("request_delay", 2.0)))
        except ImportError:
            print("trendspy is not installed: the Trends half is NA (pip install -e \".[trends]\")")
    ref = str(cfg["trend"]["reference_query"])
    live = tr is not None
    rows = []
    for nid in ids:
        q = quick.get(nid) or {}
        items = (queries.get(nid) or {}).get("en") or []
        series = kp_series(ws, items, dfs)
        last3, prev3 = quarter_months(series)
        mom, rel = screen.f(q.get("us_momentum")), screen.f(q.get("us_momentum_rel"))
        row = {"niche_id": nid, "quarter": f"{last3[0]}..{last3[-1]}" if last3 else "", "kp_momentum": mom, "kp_rel": rel,
               "kp_segment_median": (mom - rel) if mom is not None and rel is not None else None,
               "kp_reversed": q.get("us_reversed", ""), "gt_reference": ref, "gt_status": "NA"}
        if last3:
            row["kp_last3"], row["kp_prev3"] = sum(series.get(m, 0) for m in last3), sum(series.get(m, 0) for m in prev3)
        anchor = next((it["q"] for it in items if it.get("anchor")), None)
        gt_rel = None
        if anchor and last3 and not getattr(args, "no_trends", False):
            row["gt_anchor"] = anchor
            timeframe = f"{prev3[0]}-01 {month_end(last3[-1])}"
            try:
                data = gt_fetch(tr, ws.cache("screen_trends"), [anchor, ref], timeframe, "US",
                                float(cfg["trend"]["pause_seconds"]), live)
            except RateLimited as e:
                print(f"  Google Trends rate limit ({e}); the remaining niches read the cache only - run the stage "
                      "again later to fill them")
                live, data = False, None
            a, b = quarter_ratio(data, anchor, last3, prev3), quarter_ratio(data, ref, last3, prev3)
            row["gt_anchor_ratio"], row["gt_reference_ratio"] = a, b
            if a is not None and b is not None and b > -1:
                gt_rel = (1 + a) / (1 + b) - 1
                row["gt_status"] = "ok"
            else:
                row["gt_status"] = "no data" if data else ("failed" if live else "not fetched")
        row["gt_rel"] = gt_rel
        row["verdict"], row["reason"] = verdict(rel, gt_rel, cfg)
        rows.append(row)
        print(f"  {nid:36} KP {('%+.0f%%' % (100 * rel)) if rel is not None else 'NA':>6} vs segment  "
              f"Trends {('%+.0f%%' % (100 * gt_rel)) if gt_rel is not None else row['gt_status']:>6}  -> {row['verdict']}")
    screen.write_rows(ws.out("screen_trend.csv"), rows, COLS)
    print("->", ws.out("screen_trend.csv"))
