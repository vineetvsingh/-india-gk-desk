#!/usr/bin/env python3
"""Refresh data/feed.json with exam-relevant headlines from public news feeds.

Runs hourly on GitHub Actions (see .github/workflows/update.yml) and needs nothing
beyond the Python standard library: no API key, no paid service.

Only the headline, source name, link and time are stored, never article text.
The file is rewritten only when the list of headlines actually changes, so
"updated" is the time the newest change was picked up.
"""
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "feed.json"
KEEP_DAYS = 10      # drop headlines older than this
MAX_ITEMS = 400     # hard cap on the stored list
PER_FEED = 40       # newest items taken from any one feed per run
AGENT = "Mozilla/5.0 (compatible; gk-feed-reader)"

GNEWS = "https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q="
# Google News searches are limited to these publishers, so local news from other countries stays out.
INDIAN = "(" + "+OR+".join("site:" + d for d in (
    "pib.gov.in", "newsonair.gov.in", "ddnews.gov.in", "thehindu.com", "indianexpress.com",
    "hindustantimes.com", "business-standard.com", "livemint.com", "economictimes.indiatimes.com",
    "timesofindia.indiatimes.com", "ndtv.com")) + ")+"

# (source name, url, fallback category or None)
# With a fallback category every headline is kept; with None a headline is kept
# only if it matches one of the exam topics in RULES below.
FEEDS = [
    ("News On AIR", "https://www.newsonair.gov.in/category/national/feed/", "National"),
    ("News On AIR", "https://www.newsonair.gov.in/category/international/feed/", "World"),
    ("News On AIR", "https://www.newsonair.gov.in/category/business/feed/", "Economy"),
    ("News On AIR", "https://www.newsonair.gov.in/category/sports/feed/", "Sports"),
    ("RBI", "https://www.rbi.org.in/pressreleases_rss.xml", "Economy"),
    ("The Hindu", "https://www.thehindu.com/news/national/feeder/default.rss", None),
    ("The Hindu", "https://www.thehindu.com/business/Economy/feeder/default.rss", None),
    ("The Hindu", "https://www.thehindu.com/sci-tech/science/feeder/default.rss", None),
    ("The Hindu", "https://www.thehindu.com/news/international/feeder/default.rss", None),
    ("The Indian Express", "https://indianexpress.com/section/upsc-current-affairs/feed/", "Exam prep"),
    ("The Indian Express", "https://indianexpress.com/section/explained/feed/", None),
    # Google News searches: the real publisher is the " - Name" suffix of each title.
    ("Google News", GNEWS + INDIAN + "(%22sworn+in+as%22+OR+%22appointed+as%22+OR+%22takes+charge+as%22+OR+%22assumes+charge+as%22)+when:2d", None),
    ("Google News", GNEWS + "site:pib.gov.in+when:2d", "Government"),
    ("Google News", GNEWS + INDIAN + "India+(award+OR+prize+OR+medal+OR+%22world+champion%22)+when:1d", None),
]

# First match wins, so the most specific topics come first.
RULES = [
    ("Appointments", r"\b(appointed|appoints|sworn[- ]in|swearing[- ]in|takes? charge|took charge|assumes? charge|assumed charge|takes over as|took over as|named (as )?(the )?(new|next)|elected (as )?(the )?(president|vice[- ]president|speaker|chairman|chairperson|chief minister|prime minister)|new (chief|director|chairman|chairperson|governor|secretary|cji|cds|cec)|resigns|steps down|retires as|succeeds)\b"),
    ("Awards", r"\b(award|awards|awarded|prize|padma|bharat ratna|nobel|booker|jnanpith|gallantry|param vir|ashoka chakra|dadasaheb phalke|oscar|honoured with|conferred)\b"),
    ("Sports", r"\b(medal|medals|championships?|world cup|olympics?|paralympics?|asian games|commonwealth games|trophy|grand slam|icc|fifa|bcci|issf|khelo india|grandmaster|world champion|cricket|hockey|badminton|wrestling|archery|shooter|athletics)\b"),
    ("Defence", r"\b(army|navy|naval|air force|iaf|drdo|missile|defence|warship|submarine|coast guard|bsf|crpf|military exercise|joint exercise|fighter jet|tejas|brahmos|agni)\b"),
    ("Science", r"\b(isro|satellite|gaganyaan|chandrayaan|aditya[- ]l1|spacecraft|space station|nasa|vaccine|quantum|semiconductor|nuclear|supercomputer|genome|species|tiger reserve|ramsar|biodiversity|cop\d+|climate|cyclone|earthquake)\b"),
    ("Economy", r"\b(rbi|repo rate|gdp|inflation|gst|budget|fiscal|sebi|rupee|forex|exports?|imports?|trade deficit|monetary policy|upi|nabard|fdi|iip|pmi|finance commission|niti aayog|msp|disinvestment|bank rate|crr|slr)\b"),
    ("Polity", r"\b(bill|parliament|lok sabha|rajya sabha|ordinance|constitution|constitutional|supreme court|election commission|cabinet approves|union cabinet|amendment|president'?s rule|delimitation|census|yojana|assembly elections?|by-?election|collegium|cji|finance commission|law commission)\b"),
    ("World", r"\b(summit|g20|g7|brics|united nations|unsc|unga|bilateral|mou|treaty|quad|sco|asean|saarc|imf|world bank|wto|nato|state visit|free trade agreement|fta|ceasefire|secretary-general)\b"),
    ("Reports", r"\b(index|ranking|rankings|ranks|ranked|survey|report (released|finds|says|shows))\b"),
    ("Days", r"\b((world|national|international) [\w' -]{2,30} day|diwas|jayanti|divas)\b"),
]
RULES = [(c, re.compile(p, re.I)) for c, p in RULES]

SKIP = re.compile(
    r"auction|money market operations|treasury bills|directions under section|live updates|live score|"
    r"horoscope|in pics|in pictures|photos:|watch:|podcast|crossword|monetary penalty|quiz|stocks to watch|"
    r"gold rate|petrol price|weather today|^photo album$|^oil prices? (up|down)$",
    re.I,
)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "application/rss+xml, application/xml, text/xml"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


def clean(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


def key(head):
    return re.sub(r"[^a-z0-9]+", "", head.lower())[:90]


def topic(head, fallback):
    for cat, rx in RULES:
        if rx.search(head):
            return cat
    return fallback


def read_feed(source, url, fallback, now):
    out = []
    root = ET.fromstring(fetch(url))
    for it in list(root.iter("item"))[: PER_FEED * 3]:
        head = clean(it.findtext("title"))
        link = clean(it.findtext("link"))
        if not head or not link.startswith(("http://", "https://")):
            continue
        src = source
        if source == "Google News" and " - " in head:
            head, src = (clean(p) for p in head.rsplit(" - ", 1))
            if "pib.gov.in" in src.lower() or src.lower().startswith("press information bureau"):
                src = "PIB"
        # English headlines only: skip anything that is mostly non-Latin script.
        if sum(ord(c) > 0x024F for c in head) > len(head) * 0.3:
            continue
        if SKIP.search(head):
            continue
        cat = topic(head, fallback)
        if not cat:
            continue
        try:
            t = parsedate_to_datetime(clean(it.findtext("pubDate")))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            t = t.astimezone(timezone.utc)
        except Exception:
            t = now
        if t > now:
            t = now
        out.append({"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "cat": cat, "head": head[:220], "src": src[:60], "url": link})
    out.sort(key=lambda x: x["t"], reverse=True)
    return out[:PER_FEED]


def main():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        old = json.loads(OUT.read_text(encoding="utf-8"))
    except Exception:
        old = {"updated": "", "items": []}

    items, seen_heads, seen_urls, failed = [], set(), set(), []

    def add(x):
        k = key(x["head"])
        if not k or k in seen_heads or x["url"] in seen_urls:
            return
        seen_heads.add(k)
        seen_urls.add(x["url"])
        items.append(x)

    # Existing headlines go in first so a story keeps the time and topic it first appeared with.
    for x in old.get("items", []):
        add(x)
    for source, url, fallback in FEEDS:
        try:
            for x in read_feed(source, url, fallback, now):
                add(x)
        except Exception as e:  # one broken feed must not stop the rest
            failed.append(f"{source}: {type(e).__name__}: {e}")

    cutoff = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    items = sorted((x for x in items if x["t"] >= cutoff), key=lambda x: x["t"], reverse=True)[:MAX_ITEMS]

    for f in failed:
        print("feed failed -", f, file=sys.stderr)
    if len(failed) == len(FEEDS):
        print("every feed failed; keeping the existing file", file=sys.stderr)
        return 1
    if items == old.get("items"):
        print(f"no new headlines ({len(items)} stored)")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "items": items}, ensure_ascii=False, indent=0) + "\n",
        encoding="utf-8",
    )
    print(f"{len(items)} headlines stored ({len(items) - len(old.get('items', []))} net change)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
