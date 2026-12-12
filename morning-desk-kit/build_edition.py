#!/usr/bin/env python3
"""
The Morning Desk: build one daily edition without Claude.

It reads public news feeds and free data sources, picks today's items, and writes
    docs/data/editions/YYYY-MM-DD.json
    docs/data/toc.json
which the static page in docs/index.html displays as a browsable archive.

Usage
    python build_edition.py                 build today's edition (Nairobi date)
    python build_edition.py --date 2026-12-14   build for another date
    python build_edition.py --check-feeds   test every feed in sources.json and exit
    python build_edition.py --dry-run       build but print instead of saving
    python build_edition.py --only-if-missing   backup mode: skip if today's edition exists

Optional AI (any OpenAI-compatible service, e.g. OpenAI, Gemini, Groq,
OpenRouter or a local Ollama). Set these environment variables:
    LLM_BASE_URL   e.g. https://api.openai.com/v1  or  http://localhost:11434/v1
    LLM_API_KEY    the key (leave empty for a local Ollama)
    LLM_MODEL      e.g. gpt-4o-mini, gemini-2.0-flash, llama3.1
    LLM_WRITE_ESSAY=1   also write an original essay instead of linking a long read
Without them, summaries come from the publishers' feeds and the essay is a
hand-picked free long read.
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import os
import random
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "docs"
DATA = DOCS / "data"
EDITIONS = DATA / "editions"
STATE = ROOT / "state"
TZ = ZoneInfo("Africa/Nairobi")
EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
TIMEOUT = 25
UA = os.environ.get("MD_USER_AGENT", "MorningDesk/1.0 (personal daily digest)")

# Weekday (Monday=0) -> essay kind
ROTATION = {0: "Theology", 1: "Philosophy", 2: "Long-form idea", 3: "Theology",
            4: "Philosophy", 5: "Long-form idea", 6: "Theology"}
ESSAY_KEY = {"Theology": "theology", "Philosophy": "philosophy", "Long-form idea": "ideas"}

CATALOGUE = ROOT / "catalogue" / "african_fiction.json"
ARCHIVE_ERAS = {"ancient", "early", "classic", "modern"}   # first published before 2000

session = requests.Session()
session.headers.update({"User-Agent": UA, "Accept": "*/*"})


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def get(url, **kw):
    r = session.get(url, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


# ---------------------------------------------------------------- text helpers
BOILER = re.compile(r"(The post .{0,200} appeared first on .*$)|(Continue reading.*$)|(Read more.*$)|(\[…\]|\[\.\.\.\])", re.I)


def clean(text, limit=320):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    text = BOILER.sub("", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[:end + 1] if end > 80 else cut.rsplit(" ", 1)[0] + "…"


def norm_title(t):
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower())[:8])


def seeded(date_iso, salt):
    return random.Random(int(hashlib.sha256(f"{date_iso}:{salt}".encode()).hexdigest(), 16) % (2 ** 32))


# ---------------------------------------------------------------- optional AI
LLM_URL = os.environ.get("LLM_BASE_URL", "").strip()
LLM_KEY = os.environ.get("LLM_API_KEY", "").strip()
LLM_MODEL = os.environ.get("LLM_MODEL", "").strip()


def llm(prompt, max_tokens=500, temperature=0.4):
    if not (LLM_URL and LLM_MODEL):
        return None
    try:
        headers = {"Authorization": f"Bearer {LLM_KEY}"} if LLM_KEY else {}
        r = session.post(LLM_URL.rstrip("/") + "/chat/completions", headers=headers, timeout=180, json={
            "model": LLM_MODEL, "max_tokens": max_tokens, "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()
    except Exception as e:  # never let the AI step break the edition
        log("  ! AI step skipped:", e)
        return None


def ai_takeaway(item):
    if not (LLM_URL and LLM_MODEL) or not item.get("summary"):
        return item
    out = llm("Rewrite this news item as a plain-language takeaway of one or two short sentences. "
              "Use only facts stated below; do not add anything. Reply with the sentences only.\n\n"
              f"Headline: {item['headline']}\nText: {item['summary']}", max_tokens=120)
    if out and 20 < len(out) < 500:
        item["summary"] = out.strip().strip('"')
    return item


# ---------------------------------------------------------------- feeds
def read_feed(src):
    try:
        f = feedparser.parse(get(src["url"]).content)
    except Exception as e:
        log(f"  ! {src['name']}: {e}")
        return []
    out = []
    google = "news.google.com" in src["url"]
    for e in f.entries:
        link = (e.get("link") or "").strip()
        if not link.startswith(("https://", "http://")):
            continue
        ts = None
        for k in ("published_parsed", "updated_parsed"):
            if e.get(k):
                ts = dt.datetime(*e[k][:6], tzinfo=dt.timezone.utc)
                break
        title = clean(e.get("title"), 220)
        summary = clean(e.get("summary") or e.get("description"), 320)
        source = src.get("source") or src["name"]
        if google and " - " in title:            # "Headline - Publisher"
            title, source = title.rsplit(" - ", 1)
            summary = ""                          # Google repeats the title here
        if summary and norm_title(summary) == norm_title(title):
            summary = ""
        inc = [w.lower() for w in src.get("include", [])]
        if inc:
            hay = (title + " " + summary + " " + " ".join(t.get("term", "") for t in e.get("tags", []))).lower()
            if not any(w in hay for w in inc):
                continue
        out.append({"headline": (src.get("prefix", "") + title).strip(), "summary": summary, "url": link,
                    "source": source, "author": clean(src.get("author") or e.get("author") or "", 80),
                    "ts": ts, "feed": src["name"]})
    return out


def pick(sources, n, used, now, max_age_hours=None, one_per_feed=False):
    pools = []
    for s in sources:
        items = [i for i in read_feed(s) if i["url"] not in used]
        if max_age_hours:
            fresh = [i for i in items if i["ts"] and (now - i["ts"]).total_seconds() <= max_age_hours * 3600]
            items = fresh or [i for i in items if not i["ts"]][:2]
        items.sort(key=lambda i: i["ts"] or EPOCH, reverse=True)
        if items:
            pools.append(items)
    picked, titles, authors = [], set(), set()
    while len(picked) < n and any(pools):
        for p in pools:
            while p:
                it = p.pop(0)
                key = norm_title(it["headline"])
                if key in titles:
                    continue
                if one_per_feed and (it["author"] or it["feed"]).lower() in authors:
                    continue
                titles.add(key)
                authors.add((it["author"] or it["feed"]).lower())
                picked.append(it)
                if one_per_feed:
                    p.clear()
                break
            if len(picked) >= n:
                break
    return picked


def public(item, *keep):
    base = {"headline": item["headline"], "summary": item.get("summary", ""), "url": item["url"], "source": item["source"]}
    for k in keep:
        if item.get(k):
            base[k] = item[k]
    return base


# ---------------------------------------------------------------- sections
def build_banner(cfg, state, now, date_iso):
    items = pick(cfg.get("banner", []), 6, set(state["banner_urls"]), now)
    if items:
        it = seeded(date_iso, "banner").choice(items)
        return public(it)
    try:  # fallback: Wikipedia's featured article of the day
        d = now.astimezone(TZ)
        j = get(f"https://api.wikimedia.org/feed/v1/wikipedia/en/featured/{d:%Y/%m/%d}").json()
        tfa = j.get("tfa") or {}
        return {"headline": tfa.get("titles", {}).get("normalized", "Today's featured article"),
                "summary": clean(tfa.get("extract"), 450), "source": "Wikipedia",
                "url": tfa.get("content_urls", {}).get("desktop", {}).get("page", "https://en.wikipedia.org")}
    except Exception as e:
        log("  ! banner fallback:", e)
        return None


def build_essay(cfg, state, now, weekday, toc):
    kind = ROTATION[weekday]
    if LLM_URL and LLM_MODEL and os.environ.get("LLM_WRITE_ESSAY") == "1":
        past = "; ".join(t.get("essay_title", "") for t in toc[:120])
        brief = {"Theology": "a think-piece drawing on the Christian theological tradition from Augustine onward",
                 "Philosophy": "a think-piece on a philosophical question, thinker or school",
                 "Long-form idea": "an essay on a fascinating concept from science, history, mathematics, economics, art or nature"}[kind]
        out = llm(f"Write {brief}, about 850 words, for a thoughtful general reader in Nairobi. "
                  "Be strictly accurate about names, dates and texts; if unsure of a detail, leave it out. "
                  f"Do not repeat any of these past topics: {past}. "
                  'Reply with JSON only: {"title": "...", "dek": "one or two sentences", "body": ["paragraph", "..."]}',
                  max_tokens=2200, temperature=0.7)
        try:
            j = json.loads(re.search(r"\{.*\}", out or "", re.S).group(0))
            body = [str(p).strip() for p in j["body"] if str(p).strip()]
            if j.get("title") and len(body) >= 5:
                return {"kind": kind, "title": j["title"], "dek": j.get("dek", ""), "body": body,
                        "reading_minutes": max(3, round(sum(len(p.split()) for p in body) / 220)),
                        "byline": "Written by AI from the optional essay setting; check facts before quoting."}
        except Exception as e:
            log("  ! AI essay failed, using a long read instead:", e)
    srcs = cfg.get("essay", {}).get(ESSAY_KEY[kind], [])
    items = pick(srcs, 1, set(state["essay_urls"]), now)
    if not items:
        return None
    it = items[0]
    return {"kind": kind, "title": it["headline"], "dek": it["summary"], "body": [],
            "url": it["url"], "source": it["source"], "author": it["author"], "external": True}


def build_quote(date_iso):
    quotes = json.loads((ROOT / "quotes.json").read_text(encoding="utf-8"))
    day = (dt.date.fromisoformat(date_iso) - dt.date(2026, 1, 1)).days
    return quotes[day % len(quotes)] if quotes else None


def stooq_close(symbol):
    r = get(f"https://stooq.com/q/d/l/?s={symbol}&i=d")
    rows = [l.split(",") for l in r.text.strip().splitlines()[1:] if l.count(",") >= 4]
    rows = [x for x in rows if x[4] not in ("", "N/D")]
    if len(rows) < 2:
        raise ValueError("no data")
    return float(rows[-1][4]), float(rows[-2][4]), rows[-1][0]


def build_markets(prev_raw):
    rows, raw, sources = [], {}, []

    def add(key, label, value, change_pct=None, fmt="{:,.2f}", unit=""):
        raw[key] = value
        if change_pct is None and key in prev_raw and prev_raw[key]:
            change_pct = (value - prev_raw[key]) / prev_raw[key] * 100
        if change_pct is None or abs(change_pct) < 0.05:
            ch, d = ("steady" if change_pct is not None else ""), "flat"
        else:
            ch, d = f"{abs(change_pct):.1f}% d", ("up" if change_pct > 0 else "down")
        rows.append({"label": label, "value": unit + fmt.format(value), "change": ch, "dir": d})

    try:
        j = get("https://open.er-api.com/v6/latest/USD").json()
        add("usdkes", "USD / KES", float(j["rates"]["KES"]))
        sources.append({"name": "ExchangeRate-API", "url": "https://www.exchangerate-api.com"})
    except Exception as e:
        log("  ! USD/KES:", e)
    for key, label, sym, unit, fmt in [("brent", "Brent crude", "cb.f", "$", "{:,.2f}"),
                                       ("gold", "Gold", "xauusd", "$", "{:,.0f}"),
                                       ("spx", "S&P 500", "^spx", "", "{:,.0f}"),
                                       ("us10y", "US 10-year yield", "10usy.b", "", "{:.2f}%")]:
        try:
            last, prev, _ = stooq_close(sym)
            add(key, label, last, (last - prev) / prev * 100, fmt, unit)
        except Exception as e:
            log(f"  ! {label}:", e)
    if any(k in raw for k in ("brent", "gold", "spx", "us10y")):
        sources.append({"name": "Stooq", "url": "https://stooq.com"})
    try:
        j = get("https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "bitcoin", "vs_currencies": "usd", "include_24hr_change": "true"}).json()["bitcoin"]
        add("btc", "Bitcoin", float(j["usd"]), float(j.get("usd_24h_change") or 0), "{:,.0f}", "$")
        sources.append({"name": "CoinGecko", "url": "https://www.coingecko.com"})
    except Exception as e:
        log("  ! Bitcoin:", e)
    if not rows:
        return None, raw
    return {"as_of": "Latest available closes when this edition was built; change is on the previous day",
            "rows": rows, "sources": sources}, raw


def build_on_this_day(now, date_iso):
    d = now.astimezone(TZ)
    try:
        j = get(f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/selected/{d:%m/%d}").json()
        events = [e for e in j.get("selected", []) if e.get("text") and e.get("pages")]
        older = [e for e in events if int(e.get("year", 3000)) < 2000] or events
        e = seeded(date_iso, "otd").choice(older)
        page = e["pages"][0]
        return {"headline": f"{d.day} {d:%B} {e['year']}: {clean(e['text'], 160)}",
                "summary": clean(page.get("extract"), 380), "source": "Wikipedia",
                "url": page.get("content_urls", {}).get("desktop", {}).get("page", "https://en.wikipedia.org")}
    except Exception as e:
        log("  ! on this day:", e)
        return None


def build_nba(now):
    us_day = (now.astimezone(TZ) - dt.timedelta(days=1)).date()
    out = {"night_of": f"{us_day:%A} {us_day.day} {us_day:%B}", "games": [], "notes": []}
    try:
        j = get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
                params={"dates": us_day.strftime("%Y%m%d")}).json()
        for ev in j.get("events", []):
            comp = (ev.get("competitions") or [{}])[0]
            status = comp.get("status") or ev.get("status") or {}
            if not status.get("type", {}).get("completed"):
                continue
            teams = comp.get("competitors", [])
            if len(teams) != 2:
                continue
            w = next((t for t in teams if t.get("winner")), max(teams, key=lambda t: int(t.get("score", 0))))
            l = teams[1] if teams[0] is w else teams[0]
            ws, ls = int(w.get("score", 0)), int(l.get("score", 0))
            period = int(status.get("period") or 4)
            tag = ("Overtime" if period == 5 else f"{period - 4} overtimes") if period > 4 else ("Blowout" if ws - ls >= 20 else None)
            best = None
            for t in teams:
                for cat in t.get("leaders", []):
                    if cat.get("name") in ("points", "pointsPerGame") and cat.get("leaders"):
                        ld = cat["leaders"][0]
                        val = float(ld.get("value") or 0)
                        if not best or val > best[0]:
                            best = (val, ld.get("athlete", {}).get("displayName", ""), t["team"].get("shortDisplayName", ""))
            note = f"Top scorer: {best[1]} ({best[2]}), {int(best[0])} points." if best and best[1] else ""
            g = {"winner": w["team"]["displayName"], "winner_score": ws,
                 "loser": l["team"]["displayName"], "loser_score": ls, "note": note}
            if tag:
                g["tag"] = tag
            out["games"].append(g)
        rank = lambda g: 0 if "vertime" in str(g.get("tag")) else 1 if g.get("tag") == "Blowout" else 2
        out["games"].sort(key=rank)
    except Exception as e:
        log("  ! NBA scores:", e)
    try:
        arts = get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/news").json().get("articles", [])
        for a in arts[:2]:
            url = a.get("links", {}).get("web", {}).get("href")
            if url:
                out["notes"].append({"headline": clean(a.get("headline"), 160), "summary": clean(a.get("description"), 240),
                                     "url": url, "source": "ESPN"})
    except Exception as e:
        log("  ! NBA news:", e)
    if not out["games"]:
        out["notes"].insert(0, {"headline": "No completed games found", "summary": "Either there were no games last night or the scores were not available when this edition was built.", "url": "https://www.nba.com/games", "source": "NBA.com"})
    return out



# ---------------------------------------------------------------- fiction
def story_item(s, tag):
    bits = [s.get("country", ""), str(s.get("year", ""))]
    if s.get("translator"):
        bits.append(f"translated from {s.get('language', 'the original')} by {s['translator']}")
    if s.get("form") and s.get("form") not in ("short story",):
        bits.append(s["form"] + ("" if s.get("complete", True) or "excerpt" in s["form"] else ", excerpt"))
    if s.get("award"):
        bits.append(s["award"].split(";")[0].strip())
    summary = s.get("teaser", "")
    if s.get("content_note"):
        summary = (summary + " Content note: " + s["content_note"]).strip()
    return {"headline": s["title"], "author": s["author"], "source": s.get("source", ""), "url": s["url"],
            "summary": summary, "cta": "Read the story", "tag": tag,
            "meta": " \u00b7 ".join(b for b in bits if b), "region": s.get("region", ""), "catalogue_id": s.get("id")}


def pick_fiction(cfg, state, now, date_iso):
    """Three pieces a day by three different African writers, from different regions where possible:
    1. "From the archive": first published before 2000 (fiction by preference).
    2. "Recent": recent fiction, either a new post from an African magazine feed or a catalogue story.
    3. "True story": creative nonfiction (memoir, personal essay, narrative reportage), or a new post
       from a storytelling blog such as Bikozulu. Never more than one true story a day, so if the
       archive piece is itself a true story, the third piece is fiction."""
    cat = load_json(CATALOGUE, {"stories": []})
    stories = [s for s in cat.get("stories", []) if s.get("status") == "verified" and s.get("url")]
    used = set(state["fiction_urls"])
    yesterday = {a.lower() for a in state["last_fiction_authors"]}
    region_last = state.setdefault("fiction_region_last", {})
    rng = seeded(date_iso, "fiction")

    author_last = state.setdefault("fiction_author_last", {})
    today = dt.date.fromisoformat(date_iso)
    recent_authors = {a for a, d in author_last.items()
                      if 0 <= (today - dt.date.fromisoformat(d)).days < 14}

    url_last = state.setdefault("fiction_url_last", {})

    def key(x):                                     # several tales can share one book link
        return x.get("id") or x.get("catalogue_id") or x["url"]

    def is_true(x):
        return x.get("kind") == "true"

    def rested(x, days=120):                        # never repeat a piece within 120 days
        last = url_last.get(key(x))
        return last is None or (today - dt.date.fromisoformat(last)).days >= days

    def choose(pool, avoid_authors, avoid_regions=()):
        pool = [x for x in pool if key(x) not in taken_keys]
        strict = [x for x in pool if x["author"].lower() not in avoid_authors | recent_authors]
        pool = strict or [x for x in pool if x["author"].lower() not in avoid_authors]
        unused = [x for x in pool if key(x) not in used and key(x) not in url_last]
        base = pool
        if unused:
            pool = unused
        else:                                       # all shown before: longest-rested first
            pool = next((t for t in ([x for x in base if rested(x, n)] for n in (120, 60, 30)) if t), None)
            if pool is None:                        # last resort: the one shown longest ago
                pool = sorted(base, key=lambda x: url_last.get(key(x), ""))[:1]
        pool = [x for x in pool if x.get("region") not in avoid_regions] or pool
        pool.sort(key=lambda x: (region_last.get(x.get("region", ""), ""), rng.random()))
        return pool[0] if pool else None

    picks, taken_keys = [], set()

    def add(s, tag):
        if not s:
            return False
        item = story_item(s, tag) if "title" in s else s
        picks.append(item)
        taken_keys.add(key(s))
        return True

    def taken():
        return yesterday | {p["author"].lower() for p in picks}

    def regions():
        return {p.get("region") for p in picks if p.get("region")}

    archive = [x for x in stories if x.get("era") in ARCHIVE_ERAS]
    contemporary = [x for x in stories if x.get("era") not in ARCHIVE_ERAS]

    # 1. From the archive (fiction first; a true story only if no archive fiction is left)
    old = choose([x for x in archive if not is_true(x)], yesterday) or choose(archive, yesterday)
    if not add(old, "True story · from the archive" if old and is_true(old) else "From the archive"):
        log("  ! no unused archive story available; using a recent one (add more to the catalogue)")
        add(choose([x for x in contemporary if not is_true(x)], yesterday), "Recent")
    true_used = any(p.get("tag", "").startswith("True story") for p in picks)

    # New posts from the feeds (last 21 days). Feeds marked "blog" (Bikozulu, Magunga) feed the third slot.
    fcfg = cfg.get("fiction", {})
    fresh = {"fiction": [], "blog": []}
    for f in fcfg.get("feeds", []):
        for it in read_feed(f):
            if it["url"] in used or (it["ts"] and (now - it["ts"]).days > 21):
                continue
            author = it["author"] or f.get("author") or it["source"]
            if author.lower() in recent_authors:
                continue
            blog = f.get("kind") == "blog"
            fresh["blog" if blog else "fiction"].append({
                "headline": it["headline"], "author": author, "source": it["source"], "url": it["url"],
                "summary": it["summary"], "cta": "Read the story", "tag": "From the blogs" if blog else "New writing",
                "meta": f.get("country", ""), "region": f.get("region", ""), "ts": it["ts"]})
    for k in fresh:
        fresh[k].sort(key=lambda x: x["ts"] or EPOCH, reverse=True)

    def fresh_pick(kind):
        pool = [x for x in fresh[kind] if x["author"].lower() not in taken() and x["url"] not in taken_keys]
        if not pool:
            return None
        x = next((x for x in pool if x["region"] not in regions()), pool[0])
        x = dict(x); x.pop("ts", None); x["catalogue_id"] = x["url"]
        fresh[kind] = [y for y in fresh[kind] if y["url"] != x["url"]]
        return x

    def recent_fiction():
        if rng.random() < fcfg.get("new_post_share", 0.5):
            x = fresh_pick("fiction")
            if x:
                return x
        s = choose([x for x in contemporary if not is_true(x)], taken(), regions())
        return story_item(s, "Recent") if s else fresh_pick("fiction")

    # 2. Recent fiction
    r = recent_fiction()
    if r:
        picks.append(r); taken_keys.add(r.get("catalogue_id") or r["url"])

    # 3. True story, or a new blog post; fiction instead if the archive piece was already a true story
    third = None
    if not true_used:
        if rng.random() < 0.5:
            third = fresh_pick("blog")
        if not third:
            s = choose([x for x in stories if is_true(x)], taken(), regions())
            third = story_item(s, "True story") if s else None
        if not third:
            third = fresh_pick("blog")
    if not third:
        third = recent_fiction()
    if third:
        picks.append(third)
    return picks

# ---------------------------------------------------------------- state & files
def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path, obj, indent=1):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")
    tmp.replace(path)


def load_state():
    s = load_json(STATE / "used.json", {})
    for k in ("news_urls", "banner_urls", "essay_urls", "fiction_urls"):
        s.setdefault(k, [])
    s.setdefault("last_fiction_authors", [])
    s.setdefault("market_raw", {})
    s.setdefault("fiction_region_last", {})
    return s


def check_feeds(cfg):
    groups = [("banner", cfg.get("banner", []))]
    groups += [(f"essay/{k}", v) for k, v in cfg.get("essay", {}).items()]
    groups += [(s["id"], s["feeds"]) for s in cfg.get("sections", [])]
    groups += [("fiction", cfg.get("fiction", {}).get("feeds", []))]
    bad = 0
    for name, feeds in groups:
        for f in feeds:
            items = read_feed(f)
            newest = max((i["ts"] for i in items if i["ts"]), default=None)
            ok = "OK " if items else "BAD"
            bad += not items
            print(f"{ok} {name:<16} {len(items):>3} items  newest {newest:%Y-%m-%d}  {f['name']}" if newest
                  else f"{ok} {name:<16} {len(items):>3} items  {f['name']}  {f['url']}")
    print(f"\n{bad} feed(s) returned nothing. Fix or remove them in sources.json." if bad else "\nAll feeds answered.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="Nairobi date YYYY-MM-DD (default: today)")
    ap.add_argument("--check-feeds", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only-if-missing", action="store_true",
                    help="backup mode: do nothing if today's edition already exists (e.g. Claude made it)")
    args = ap.parse_args()

    cfg = load_json(ROOT / "sources.json", None)
    if not cfg:
        sys.exit("sources.json is missing or not valid JSON")
    if args.check_feeds:
        return check_feeds(cfg)

    now = dt.datetime.now(dt.timezone.utc)
    local = now.astimezone(TZ)
    date_iso = args.date or local.date().isoformat()
    day = dt.date.fromisoformat(date_iso)
    weekday = day.weekday()
    if args.only_if_missing and (EDITIONS / f"{date_iso}.json").exists():
        log(f"Edition for {date_iso} already exists; the backup script is not needed today.")
        return
    toc = load_json(DATA / "toc.json", [])
    state = load_state()
    log(f"Building The Morning Desk for {date_iso} ({day:%A})")

    used_news = set(state["news_urls"])
    new_news = []
    sections = []
    for s in cfg.get("sections", []):
        log(f"- {s['title']}")
        items = pick(s["feeds"], s.get("count", 3), used_news, now, s.get("max_age_hours", 48))
        items = [ai_takeaway(i) for i in items]
        used_news.update(i["url"] for i in items)
        new_news += [i["url"] for i in items]
        if items:
            sections.append({"id": s["id"], "title": s["title"], "items": [public(i) for i in items]})

    log("- Fiction & stories")
    fiction = pick_fiction(cfg, state, now, date_iso)
    if fiction:
        sections.append({"id": "fiction", "title": "Fiction & stories",
                         "items": [{k: v for k, v in f.items() if k not in ("region", "catalogue_id")} for f in fiction]})

    log("- Banner, essay, quote, markets, on this day, NBA")
    banner = build_banner(cfg, state, now, date_iso)
    essay = build_essay(cfg, state, now, weekday, toc)
    markets, raw = build_markets(state.get("market_raw", {}))

    edition = {"date": date_iso, "weekday": f"{day:%A}", "generated_at": now.isoformat(timespec="seconds"),
               "schema": 1, "generator": "standalone", "banner": banner, "essay": essay,
               "quote": build_quote(date_iso), "sections": sections, "markets": markets,
               "on_this_day": build_on_this_day(now, date_iso), "nba": build_nba(now)}
    edition = {k: v for k, v in edition.items() if v is not None}

    if args.dry_run:
        print(json.dumps(edition, ensure_ascii=False, indent=1))
        return

    write_json(EDITIONS / f"{date_iso}.json", edition)
    fic = next((s for s in sections if s["id"] == "fiction"), {"items": []})["items"]
    entry = {"date": date_iso, "weekday": edition["weekday"],
             "banner": (banner or {}).get("headline", "")[:120],
             "essay_kind": (essay or {}).get("kind", ""), "essay_title": (essay or {}).get("title", ""),
             "fiction_urls": [i["url"] for i in fic], "fiction_authors": [i.get("author", "") for i in fic]}
    toc = [t for t in toc if t.get("date") != date_iso] + [entry]
    toc.sort(key=lambda t: t["date"], reverse=True)
    write_json(DATA / "toc.json", toc)

    state["news_urls"] = (state["news_urls"] + new_news)[-3000:]
    if banner:
        state["banner_urls"].append(banner["url"])
    if essay and essay.get("url"):
        state["essay_urls"].append(essay["url"])
    state["fiction_urls"] += [i["url"] for i in fic]
    state["last_fiction_authors"] = [i.get("author", "") for i in fic]
    for f in fiction:
        if f.get("region"):
            state["fiction_region_last"][f["region"]] = date_iso
        state.setdefault("fiction_author_last", {})[f["author"].lower()] = date_iso
        state.setdefault("fiction_url_last", {})[f.get("catalogue_id") or f["url"]] = date_iso
    cat = load_json(CATALOGUE, None)
    if cat:
        ids = {f.get("catalogue_id") for f in fiction}
        for st in cat.get("stories", []):
            if st.get("id") in ids and date_iso not in st.setdefault("used_on", []):
                st["used_on"].append(date_iso)
        write_json(CATALOGUE, cat)
    state["market_raw"] = raw or state.get("market_raw", {})
    write_json(STATE / "used.json", state)

    n_items = sum(len(s["items"]) for s in sections)
    log(f"Saved docs/data/editions/{date_iso}.json: {n_items} items, {len(edition.get('nba', {}).get('games', []))} NBA games")


if __name__ == "__main__":
    main()
