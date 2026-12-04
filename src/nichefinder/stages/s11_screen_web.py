"""S11 screen, F1 free floor and F3 access: what a manual check found on the web, done for every green niche.

The manual check of 2026-12-04 searched the web for who gives a niche's core job away free (eBay's card scanner, Hevy's
free log, ChatGPT's bank connection, Samsung Food) and for the data, licences and store rules the product depends on
(eBay's closed sold prices, Bible translation licences, App Store guideline 4.3 on astrology apps). The pipeline's own
signals saw none of it: the platform risk is a manual call from an older date, and the AI substitute probe knew only
the model's training data. Per green niche:
  1. plan: the LLM names the core sub-jobs buyers pay for and writes up to `web.max_queries` Google queries for the two
     questions (free floor, access), from the niche and the pipeline's own evidence (top apps and prices, open-source
     substitutes, the AI substitute probe, the manual platform note);
  2. search: Google US top 10 for each query through DataForSEO SERP (paid, about $0.002 a query; the expected cost is
     printed and a run stops before paying when the balance is below 1.5x of it); cached per run month;
  3. read: the first `web.pages_per_query` result pages of each query (forums and social sites in `web.skip_domains` are
     left out, their snippets stay), cut to the paragraphs about prices, free plans, APIs and terms;
  4. extract: the LLM reads the numbered sources and returns the free substitutes of each core job, the access items and
     two risk levels (rubrics below). Every item must cite a source; an uncited item is dropped, and a level is capped
     by what the cited items support (a free floor above 0 needs a cited free substitute; access 2 a cited closed
     resource or store rejection, access 1 a cited paid or restricted one).
Levels: free_floor 2 = the core job is given away free (a platform feature, a leader's free tier without a meaningful
cap, maintained open source, a free chatbot); 1 = free only in a limited way, or on a chatbot or platform plan the
buyer already pays for, while paid features still sell; 0 = no free way. access 2 = the product needs data, content or
an API closed to new developers, or a store category the platform rejects; 1 = paid, restricted or fragile access
(per-user fees, approval, licence limits, unofficial imports) or a saturated store category; 0 = nothing beyond common
open or cheap APIs. F1 and F3 read the levels as pass (0) / borderline (1) / fail (2).
A manual `screen:` block in config/overrides.yaml (`free_floor`, `access`, `note`) replaces the levels for a niche.
Flag P:recheck: the free floor found is above the manual platform risk (G3), so the manual call needs a fresh look.

Keys: DataForSEO (SERP) and LLM_API_KEY. Cache: data/cache/screen_web/ (search results and pages, per run month) and
the LLM cache. Output: data/out/screen_web.csv, data/out/screen_web.jsonl (the sources and cited items per niche).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import time
from urllib.parse import urlparse

from nichefinder import http, llm, niches as nf_niches, screen
from nichefinder.sources import dataforseo as dfs
from nichefinder.stages import s5_serp
from nichefinder.workspace import Workspace

SUMMARY = "S11 screen F1/F3: who gives a green niche's core job away free, and what data or licences it needs (web + LLM)"
KEYS: tuple[str, ...] = ("DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD", "LLM_API_KEY")
NEEDS: tuple[str, ...] = ()

COLS = ["niche_id", "status", "free_floor", "free_floor_llm", "free_reason", "access", "access_llm", "access_reason",
        "app_store_risk", "manual", "platform_risk", "flags", "n_queries", "n_sources", "n_free_cited",
        "n_access_cited", "free_items", "access_items"]
FREE_KINDS = ("platform", "leader_free_tier", "open_source", "chatbot", "free_app")
ACCESS_STATUS = ("open", "paid", "restricted", "closed")
KEYWORDS = re.compile(r"free|pric|plan|\$|api|licen|terms|subscri|premium|developer|launch|feature|paywall|trial|"
                      r"limit|access|partner|approv|reject|guideline", re.I)

PLAN_SYSTEM = ("You plan web searches for a market analyst who screens a software niche before anyone builds a product "
               "in it. Output only a JSON object.")
EXTRACT_SYSTEM = ("You are a rigorous market analyst. You get a software niche, evidence from a research pipeline (L1, L2, "
                  "...) and numbered web sources ([1], [2], ...). Use ONLY these sources for facts: if they do not say "
                  "something, leave it out, and never use your own knowledge for features, prices or dates. Every item "
                  "you return cites the one source that states it. Output only a JSON object.")

RUBRIC = (
    "Rate two levels.\n"
    "free_floor: 2 = the core job most buyers would pay for is given away free, without a meaningful cap, by a platform "
    "feature built into phones, computers or a marketplace, by a leader's free tier, by maintained open source a "
    "buyer can install, or by a free AI chatbot; 1 = it is free only in a limited way (caps, ads, a basic version), or "
    "only on a chatbot or platform plan the buyer already pays for, while paid features still sell; 0 = there is no free "
    "way to get the core job done.\n"
    "access: 2 = the product depends on data, content or an API that new developers cannot get (closed, invitation "
    "only, or licensed only to incumbents), or on a store category the platform rejects; 1 = it depends on paid or "
    "restricted access (per-user fees, approval, licences with limits), on unofficial access that can break (scraping, "
    "share-sheet imports), or on a store category the platform calls saturated; 0 = it needs nothing beyond common "
    "open or cheap APIs.\n")

EXTRACT_FIELDS = (
    "Return JSON with fields: core_jobs (list of {job, free: [{who, kind, what, since, source}], paid: [{who, price, "
    "what, source}]}; kind is one of platform, leader_free_tier, open_source, chatbot, free_app; since is the month or "
    "year the source gives, else empty); free_floor (0, 1 or 2); free_reason (one English sentence); access (list of "
    "{resource, owner, status, cost, note, source}; status is one of open, paid, restricted, closed); app_store "
    "({risk: none | saturated | rejected, note, source}); access_risk (0, 1 or 2); access_reason (one English "
    "sentence). source is the number of a web source or the id of a pipeline item such as \"L2\".")


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--niches", default="", help="comma-separated niche ids (default: every green niche)")
    p.add_argument("--dry", action="store_true", help="plan the searches (LLM, cached) and print the expected cost; "
                                                      "no searches, no pages")


# ---- local evidence ---------------------------------------------------------------------------------------------

def local_evidence(ws: Workspace, nid: str, ctx: dict) -> list[str]:
    """Pipeline facts the LLM may cite as L1, L2, ...; each is one line."""
    out = []
    apps = sorted(ctx["prices"].get(nid, []), key=lambda r: -float(r.get("ratings") or 0))[:8]
    if apps:
        parts = []
        for r in apps:
            p = [f"${r[k]}/{u}" for k, u in (("min_monthly", "month"), ("min_yearly", "year"), ("min_weekly", "week"),
                                                 ("min_lifetime", "lifetime")) if r.get(k)]
            parts.append(f"{r['name']} ({int(float(r.get('ratings') or 0)):,} ratings; " + (", ".join(p) or
                         ("in-app purchases" if r.get("has_iap") == "1" else "free")) + ")")
        out.append("App Store US top apps by ratings, with their cheapest plans: " + "; ".join(parts))
    b2b = ctx["b2b"].get(nid) or []
    if b2b:
        free = sum(1 for r in b2b if r.get("free_version") == "1")
        out.append(f"Capterra products of the niche: {len(b2b)}, with a free version: {free} ("
                   + ", ".join(r["product"] for r in b2b if r.get("free_version") == "1")[:300] + ")")
    o = ctx["oss"].get(nid) or {}
    if o.get("top_repo"):
        out.append(f"Open-source substitutes on GitHub: {o.get('relevant')} relevant repositories, {o.get('stars_1k', 0)} "
                   f"with 1,000+ stars ({o.get('maintained_1k', 0)} maintained); largest {o['top_repo']} "
                   f"({o.get('top_stars')} stars, last push {o.get('top_pushed')}){' - flag O:oss-substitute' if 'O:oss' in (o.get('flags') or '') else ''}")
    a = ctx["ai"].get(nid) or {}
    if a.get("covers") not in (None, ""):
        out.append(f"AI substitute probe: a free chatbot covers the job {a['covers']} of 2"
                   + (f", {a['covers_paid']} of 2 on a paid chatbot plan" if a.get("covers_paid") not in (None, "") else "")
                   + f"; it can do: {a.get('can_do') or '-'}; still needs a product for: {a.get('missing') or '-'}")
    m = ctx["manual"].get(nid) or {}
    if m.get("platform_risk") is not None:
        out.append(f"Manual platform risk {m['platform_risk']} of 2 (date not recorded): {m.get('platform_note') or 'no note'}")
    return out


def niche_text(n: dict, local: list[str]) -> str:
    lines = [f"Niche: {n.get('name', n['id'])}", f"Who has the job: {n.get('who', '')}", f"The job: {n.get('task', '')}",
             f"Paid product sold in this niche: {n.get('product', '')}", f"Segment: {n.get('side', '')}",
             "Named competitors: " + (", ".join(n.get("competitors") or []) or "-")]
    if local:
        lines += ["", "Evidence from the research pipeline:"] + [f"[L{i}] {t}" for i, t in enumerate(local, 1)]
    return "\n".join(lines)


# ---- plan, search, read ---------------------------------------------------------------------------------------

def plan(ws: Workspace, text: str, k: int, year: int) -> dict:
    user = (f"{text}\n\nList the 2-4 core sub-jobs buyers in this niche pay for, then write up to {k} Google searches "
            f"(English, US) that would find current {year} evidence for two questions. Free floor: who gives the core "
            "job away free - features built into platforms (Apple, Google, Samsung, Microsoft, Amazon, the big "
            "marketplaces), free tiers of the named leaders, free apps, open source, AI chatbots such as ChatGPT and "
            "Gemini and the apps inside them. Access: what data, content, APIs, licences or store approvals the product "
            "needs and whether a new developer can get them (developer API pricing and terms, licensing pages, App Store "
            "review rules). Prefer searches that name a product, a platform or an API. Return {\"core_jobs\": "
            "[\"...\"], \"queries\": [{\"q\": \"...\", \"for\": \"free_floor\" or \"access\"}]}.")
    r, _, _ = llm.chat_json(ws, [{"role": "system", "content": PLAN_SYSTEM}, {"role": "user", "content": user}],
                            max_tokens=700, temperature=0.2)
    r = r or {}
    qs, seen = [], set()
    for q in r.get("queries") or []:
        s = re.sub(r"\s+", " ", str(q.get("q") if isinstance(q, dict) else q)).strip()[:120]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            qs.append(s)
    return {"core_jobs": [str(x)[:120] for x in r.get("core_jobs") or []][:4], "queries": qs[:k]}


def _key(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def serp_cached(ws: Workspace, month: str, q: str) -> bool:
    return (ws.cache("screen_web") / f"serp_{_key(month, q)}.json").is_file()


def search(ws: Workspace, month: str, q: str) -> list[dict]:
    """Organic results (title, url, description) for one query, cached per run month."""
    path = ws.cache("screen_web") / f"serp_{_key(month, q)}.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    items, _ = dfs.serp(ws, q, use_cache=False)
    # many organic urls are google.com/goto redirects (they resolve when fetched); the real domain is in the breadcrumb
    out = [{"title": it.get("title") or "", "url": it.get("url") or "", "domain": s5_serp.domain_of(it),
            "description": it.get("description") or "", "date": it.get("timestamp") or ""}
           for it in items if it.get("type") == "organic" and it.get("url")]
    path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


TAG_BLOCK = re.compile(r"<(script|style|noscript|svg|nav|footer|header|form)\b.*?</\1>", re.S | re.I)
BREAK = re.compile(r"<\s*(br|/p|/div|/li|/h[1-6]|/tr|/section|/article)\b[^>]*>", re.I)


def html_text(raw: str) -> str:
    s = TAG_BLOCK.sub(" ", raw)
    s = BREAK.sub("\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if len(ln) >= 40)


def excerpt(text: str, limit: int) -> str:
    """The paragraphs about prices, plans, APIs and terms first, in page order, up to `limit` characters."""
    paras = text.split("\n")
    if sum(len(p) + 1 for p in paras) <= limit:
        return text
    ranked = sorted(range(len(paras)), key=lambda i: (-len(KEYWORDS.findall(paras[i])), i))
    keep, total = set(), 0
    for i in ranked:
        if total + len(paras[i]) + 1 > limit:
            continue
        keep.add(i)
        total += len(paras[i]) + 1
    return "\n".join(paras[i] for i in sorted(keep))


def read_page(ws: Workspace, month: str, url: str, limit: int) -> str:
    try:
        raw = http.get_text(url, cache=ws.cache("screen_web"), cache_key=f"page|{month}|{url}", ext=".html",
                            min_size=2000, timeout=25, tries=1, backend="auto")
    except Exception as e:  # noqa: BLE001 - a page that fails is a source without an excerpt
        print(f"    page failed: {url[:90]} ({type(e).__name__})")
        return ""
    return excerpt(html_text(raw), limit)


def domain(url: str) -> str:
    d = urlparse(url).netloc.lower()
    return d[4:] if d.startswith("www.") else d


# ---- extract and validate -------------------------------------------------------------------------------------

def sources_text(sources: list[dict]) -> str:
    out = []
    for i, s in enumerate(sources, 1):
        out.append(f"[{i}] {s['title']} - {s.get('domain') or domain(s['url'])}" + (f" ({s['date'][:10]})" if s.get("date") else "")
                   + (f"\nsnippet: {s['description']}" if s.get("description") else "")
                   + (f"\nexcerpt: {s['excerpt']}" if s.get("excerpt") else ""))
    return "\n\n".join(out)


def extract(ws: Workspace, text: str, sources: list[dict]) -> dict | None:
    user = f"{text}\n\nWeb sources:\n\n{sources_text(sources)}\n\n{RUBRIC}\n{EXTRACT_FIELDS}"
    r, _, _ = llm.chat_json(ws, [{"role": "system", "content": EXTRACT_SYSTEM}, {"role": "user", "content": user}],
                            max_tokens=2500)
    return r


def _ref(v, n_web: int, n_local: int) -> str | None:
    s = str(v).strip().strip("[]")
    if s.upper().startswith("L") and s[1:].isdigit() and 1 <= int(s[1:]) <= n_local:
        return s.upper()
    if s.isdigit() and 1 <= int(s) <= n_web:
        return s
    return None


def _level(v) -> int | None:
    try:
        x = int(v)
    except (TypeError, ValueError):
        return None
    return x if 0 <= x <= 2 else None


def validate(r: dict | None, n_web: int, n_local: int) -> dict:
    """Keep only cited items; cap each level by what the cited items support."""
    r = r or {}
    jobs, free_cited = [], 0
    for j in r.get("core_jobs") or []:
        if not isinstance(j, dict):
            continue
        free = []
        for it in j.get("free") or []:
            src = _ref((it or {}).get("source"), n_web, n_local) if isinstance(it, dict) else None
            if src and it.get("kind") in FREE_KINDS:
                free.append({"who": str(it.get("who") or "")[:60], "kind": it["kind"], "what": str(it.get("what") or "")[:160],
                             "since": str(it.get("since") or "")[:20], "source": src})
        paid = [{"who": str(it.get("who") or "")[:60], "price": str(it.get("price") or "")[:40],
                 "what": str(it.get("what") or "")[:120], "source": _ref(it.get("source"), n_web, n_local)}
                for it in j.get("paid") or [] if isinstance(it, dict) and _ref(it.get("source"), n_web, n_local)]
        free_cited += len(free)
        jobs.append({"job": str(j.get("job") or "")[:120], "free": free, "paid": paid})
    access = [{"resource": str(a.get("resource") or "")[:80], "owner": str(a.get("owner") or "")[:60],
               "status": a.get("status"), "cost": str(a.get("cost") or "")[:60], "note": str(a.get("note") or "")[:160],
               "source": _ref(a.get("source"), n_web, n_local)}
              for a in r.get("access") or [] if isinstance(a, dict) and a.get("status") in ACCESS_STATUS
              and _ref(a.get("source"), n_web, n_local)]
    st = r.get("app_store") if isinstance(r.get("app_store"), dict) else {}
    st_src = _ref(st.get("source"), n_web, n_local)
    store = {"risk": st.get("risk") if st_src and st.get("risk") in ("saturated", "rejected") else "none",
             "note": str(st.get("note") or "")[:200] if st_src else "", "source": st_src}
    ff, ar = _level(r.get("free_floor")), _level(r.get("access_risk"))
    if ff is not None and not free_cited:   # a free floor needs a cited free substitute, limited or not
        ff = 0
    closed = any(a["status"] in ("closed",) for a in access) or store["risk"] == "rejected"
    limited = any(a["status"] in ("paid", "restricted") for a in access) or store["risk"] == "saturated"
    if ar is not None:
        if ar == 2 and not closed:
            ar = 1 if limited else 0
        if ar == 1 and not (limited or closed):
            ar = 0
    return {"core_jobs": jobs, "free_floor": ff, "free_reason": str(r.get("free_reason") or "")[:300],
            "access": access, "app_store": store, "access_risk": ar,
            "access_reason": str(r.get("access_reason") or "")[:300], "n_free_cited": free_cited}


def items_text(v: dict, sources: list[dict]) -> tuple[str, str]:
    def where(src):
        if src and src.isdigit():
            s = sources[int(src) - 1]
            return s.get("domain") or domain(s["url"])
        return "pipeline " + (src or "")
    free = [f"{it['who']} ({it['kind']}{', ' + it['since'] if it['since'] else ''}): {it['what']} [{where(it['source'])}]"
            for j in v["core_jobs"] for it in j["free"]]
    acc = [f"{a['resource']} ({a['status']}{', ' + a['cost'] if a['cost'] else ''}): {a['note']} [{where(a['source'])}]"
           for a in v["access"]]
    if v["app_store"]["risk"] != "none":
        acc.append(f"App Store: {v['app_store']['risk']} - {v['app_store']['note']} [{where(v['app_store']['source'])}]")
    return " | ".join(free), " | ".join(acc)


# ---- run --------------------------------------------------------------------------------------------------------

def run(ws: Workspace, args: argparse.Namespace) -> None:
    cfg = screen.config(ws)
    w = cfg["web"]
    ids = [x.strip() for x in (args.niches or "").split(",") if x.strip()] or screen.green_ids(ws, cfg)
    if not ids:
        print("no green niches - nothing to screen")
        screen.write_rows(ws.out("screen_web.csv"), [], COLS)
        return
    niches = {n["id"]: n for n in nf_niches.load_niches(ws)}
    unknown = [i for i in ids if i not in niches]
    if unknown:
        raise SystemExit(f"unknown niche id(s): {', '.join(unknown)}")
    ctx = {"prices": {}, "b2b": {}, "oss": screen.read_rows(ws.out("oss_substitutes.csv")),
           "ai": screen.read_rows(ws.out("ai_substitute.csv")), "manual": nf_niches.overrides(ws)}
    for name, key in (("pricing_b2c.csv", "prices"), ("pricing_b2b.csv", "b2b")):
        if ws.out(name).is_file():
            for r in csv.DictReader(open(ws.out(name), encoding="utf-8")):
                ctx[key].setdefault(r["niche_id"], []).append(r)
    month = f"{ws.today:%Y-%m}"
    plans = {}
    for nid in ids:
        local = local_evidence(ws, nid, ctx)
        text = niche_text(niches[nid], local)
        plans[nid] = {"text": text, "local": local, **plan(ws, text, int(w["max_queries"]), ws.today.year)}
    todo = sorted({q for p in plans.values() for q in p["queries"] if not serp_cached(ws, month, q)})
    expected = len(todo) * dfs.COST_SERP
    print(f"{len(ids)} green niches, {sum(len(p['queries']) for p in plans.values())} searches, {len(todo)} not cached; "
          f"expected cost about ${expected:.2f}")
    if args.dry:
        for nid, p in plans.items():
            print(f"  {nid}: " + " | ".join(p["queries"]))
        return
    if expected > 0:
        bal = dfs.balance()
        print("balance before:", bal)
        if bal < expected * 1.5:
            raise SystemExit(f"DataForSEO balance ${bal:.2f} is below the expected ${expected:.2f} (x1.5 margin): "
                             "top it up and run again; nothing was paid")
    skip = tuple(str(d).lower() for d in w["skip_domains"])
    rows, details = [], []
    for nid in ids:
        p = plans[nid]
        sources, seen = [], set()
        for q in p["queries"]:
            results = None
            for attempt in range(2):   # a search-engine error on one query (40101) usually clears on a second try
                try:
                    results = search(ws, month, q)
                    break
                except dfs.AccountError as e:
                    raise SystemExit(f"DataForSEO refused the account: {e}")
                except RuntimeError as e:
                    print(f"    search failed{' again' if attempt else ', retrying'}: {q} ({str(e)[:80]})")
                    if not attempt:
                        time.sleep(10)
            if results is None:
                continue
            read = 0
            for it in results:
                if it["url"] in seen:
                    continue
                seen.add(it["url"])
                d = it.get("domain") or domain(it["url"])
                src = dict(it, query=q, excerpt="")
                if read < int(w["pages_per_query"]) and not any(d == s or d.endswith("." + s) for s in skip):
                    src["excerpt"] = read_page(ws, month, it["url"], int(w["page_chars"]))
                    read += bool(src["excerpt"])
                sources.append(src)
        manual = ((ctx["manual"].get(nid) or {}).get("screen") or {})
        pr = (ctx["manual"].get(nid) or {}).get("platform_risk")
        if sources:
            v = validate(extract(ws, p["text"], sources), len(sources), len(p["local"]))
            status = "ok"
        else:
            v = validate(None, 0, 0)
            status = "no sources"
        ff, ar = v["free_floor"], v["access_risk"]
        row = {"niche_id": nid, "status": status, "free_floor_llm": ff, "access_llm": ar, "free_reason": v["free_reason"],
               "access_reason": v["access_reason"], "app_store_risk": v["app_store"]["risk"], "platform_risk": pr,
               "n_queries": len(p["queries"]), "n_sources": len(sources), "n_free_cited": v["n_free_cited"],
               "n_access_cited": len(v["access"])}
        if _level(manual.get("free_floor")) is not None:
            ff = _level(manual["free_floor"])
        if _level(manual.get("access")) is not None:
            ar = _level(manual["access"])
        row["manual"] = manual.get("note", "set") if manual else ""
        row["free_floor"], row["access"] = ff, ar
        flags = []
        if ff is not None and isinstance(pr, int) and ff > pr:
            flags.append("P:recheck")
        row["flags"] = " ".join(flags)
        row["free_items"], row["access_items"] = items_text(v, sources)
        rows.append(row)
        details.append({"niche_id": nid, "core_jobs_planned": p["core_jobs"], "queries": p["queries"], "local": p["local"],
                        "sources": [{k: s.get(k, "") for k in ("query", "title", "domain", "url", "date")} for s in sources], **v})
        print(f"  {nid:36} free floor {ff if ff is not None else '-'}  access {ar if ar is not None else '-'}  "
              f"sources {len(sources)}  cited free {v['n_free_cited']}  {row['flags']}")
    screen.write_rows(ws.out("screen_web.csv"), rows, COLS)
    with open(ws.out("screen_web.jsonl"), "w", encoding="utf-8") as fh:
        for d in details:
            fh.write(json.dumps(d, ensure_ascii=False) + "\n")
    print("->", ws.out("screen_web.csv"), "and", ws.out("screen_web.jsonl"))
    if expected > 0:
        print(f"balance after: {dfs.balance()}")

