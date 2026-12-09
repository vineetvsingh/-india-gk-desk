#!/usr/bin/env python3
"""Check the site's facts automatically and list anything that needs a closer look.

Runs every hour on GitHub Actions, right after update_feed.py, with the Python
standard library only: no API key, no paid service, no Claude. It never changes
people.json, news.json or static.json. It writes what it finds to data/checks.json:
the page shows those items as "May be out of date", and the daily Claude update
(UPDATE_PROMPT.md) works through them first.

Kinds of item
- post: a headline since the last check of people.json suggests a post has a new
  holder, or that the holder is leaving (resigns, retires, term extended...).
  Headlines dated before people.json "checked" are ignored, so a flag clears once
  an update has looked at it and moved "checked" to the new day.
- date: an entry in people.json "upcoming" has passed, so its outcome needs adding.
- link: a source link answers 404/410 or its site no longer exists. Links are
  fetched only with --links (once a day); other runs keep the last result.
- data: something breaks the rules in CLAUDE.md (missing field, unreadable date,
  list out of order, story older than 60 days, a weekly figure gone stale).

Headline matching is keyword-based, so expect the odd false alarm. The patterns
for each post are in SPECS below; a post that is not listed there is matched on
the words of its name.

Usage: python3 scripts/check_facts.py [--links] [--no-write]
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
OUT = DATA / "checks.json"
IST = timezone(timedelta(hours=5, minutes=30))
AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MON = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
NEWS_MAX_DAYS = 60       # CLAUDE.md: drop news items older than this
WEEKLY_MAX_DAYS = 14     # a "Week ended ..." figure older than this is stale
MAX_POST_FLAGS = 30

# ---------- which headlines are about which post ----------

def rx(p):
    return re.compile(p, re.I)

# Words that say someone new is taking a post, or that the holder is going.
NEW = rx(r"\b(?:appointed|appoints?|named|names|picks?|picked|chosen|selected|nominated|nominates?|"
         r"recommends?|recommended|elected|elects?|sworn[- ]in|swearing[- ]in|takes? (?:over|charge)|took (?:over|charge)|"
         r"taking (?:over|charge)|assumes? (?:charge|office)|assumed (?:charge|office)|succeeds?|succeeded|replaces?|"
         r"replaced|designate|returns? as|returned as|additional charge|given charge|allocated|portfolios?)\b")
# For the current holder: going, or a change to the term (extension, reappointment).
LEAVE = rx(r"\b(?:resigns?|resigned|resignation|steps? down|stepped down|quits?|removed|removal|sacked|dismissed|"
           r"ousted|retires?|retired|retirement|superannuat\w*|relieved|term (?:ends?|ended|expires?|extended)|tenure|"
           r"extension|extended|re-?appointed|reappoint\w*|re-?elected|passes away|passed away|dies|died|death|"
           r"no[- ]confidence|impeach\w*)\b")
NEXT = r"\b(?:new|next|incoming)\s+(?:[\w'&-]+\s+){0,3}?(?:%s)"

# A headline about another country is skipped for an Indian post, unless it also mentions India.
FOREIGN = rx(r"\b(?:pakistan\w*|bangladesh\w*|nepal\w*|sri lanka\w*|lankan|china|chinese|america|american|britain|"
             r"british|england|russia\w*|japan\w*|german\w*|france|french|canad\w*|australia\w*|israel\w*|iran\w*|"
             r"ukrain\w*|maldiv\w*|myanmar|afghan\w*|bhutan\w*|korea\w*|taiwan\w*|turk\w*|saudi|qatar\w*|egypt\w*|"
             r"ital\w*|spain|spanish|brazil\w*|mexic\w*|south africa\w*|new zealand|singapore\w*|malaysia\w*|"
             r"indonesia\w*|thai\w*|philippin\w*|vietnam\w*|europe\w*|(?-i:US|U\.S\.|USA|UK|U\.K\.|EU|UAE))\b")
INDIA = rx(r"\b(?:india|indian|union|centre|modi)\b")
# For posts that also exist in the states (ministers, home secretary...), a headline naming a state is skipped.
STATES = (r"andhra|arunachal|assam|bihar|chhattisgarh|goa|gujarat|haryana|himachal|jharkhand|karnataka|kerala|keralam|"
          r"madhya pradesh|maharashtra|manipur|meghalaya|mizoram|nagaland|odisha|punjab|rajasthan|sikkim|tamil nadu|"
          r"telangana|tripura|uttar pradesh|uttarakhand|bengal|delhi|jammu|kashmir|j&k|puducherry|ladakh|chandigarh|"
          r"andaman|lakshadweep|dadra|daman")
LOCAL = rx(r"\b(?:%s)\b|\bassembly\b|\bdistrict\b|\bstate unit\b" % STATES)

# post (lower case) -> (core pattern, other patterns that must also match, skip state headlines, exclude pattern)
SPECS = {
    "president of india": (r"(?<!vice )(?<!vice-)\bpresident of india\b|\bindia'?s (?:new |next )?president\b|\brashtrapati\b", [], False, None),
    "vice president & rajya sabha chairman": (r"\bvice[- ]president\b|\brajya sabha chairman\b|\bchairman of (?:the )?rajya sabha\b", [], False,
                                              r"\b(?:bjp|congress|party|association|federation|club|board|bank|company|university|students?)\b"),
    "prime minister": (r"\bprime minister of india\b|\bindia'?s (?:new |next )?prime minister\b|\bindian prime minister\b", [], False, None),
    "chief justice of india": (r"\bchief justice of india\b|\bcji\b", [], False, None),
    "lok sabha speaker": (r"\blok sabha speaker\b|\bspeaker of (?:the )?lok sabha\b", [], False, r"\bdeputy\b"),
    "leader of opposition, lok sabha": (r"\bleader of (?:the )?opposition\b|\blop\b", [r"\blok sabha\b"], False, None),
    "leader of opposition, rajya sabha": (r"\bleader of (?:the )?opposition\b|\blop\b", [r"\brajya sabha\b"], False, None),
    "chief election commissioner": (r"\bchief election commissioner\b|\bcec\b", [], False, None),
    "comptroller & auditor general": (r"\bcomptroller (?:and|&) auditor general\b|\bcag\b", [], False, r"\bdeputy\b"),
    "attorney general": (r"\battorney[- ]general\b", [], False, None),
    "chief of defence staff": (r"\bchief of defen[cs]e staff\b|\bcds\b", [], False, None),
    "chief of the army staff": (r"\barmy chief\b|\bchief of (?:the )?army staff\b|\bcoas\b", [], False, r"\b(?:vice|deputy)\b"),
    "chief of the naval staff": (r"\bnavy chief\b|\bnaval chief\b|\bchief of (?:the )?naval staff\b", [], False, r"\b(?:vice|deputy)\b"),
    "chief of the air staff": (r"\b(?:air force|iaf) chief\b|\bair chief\b(?! marshal)|\bchief of (?:the )?air staff\b", [], False, r"\b(?:vice|deputy)\b"),
    "national security adviser": (r"\bnational security advis[eo]r\b|\bnsa\b", [], False, r"\bdeputy\b"),
    "director, intelligence bureau": (r"\bintelligence bureau\b|\bib (?:chief|director|head)\b", [], False, None),
    "chief, r&aw": (r"\br&aw\b|\braw (?:chief|head)\b|\bresearch and analysis wing\b", [], False, None),
    "cabinet secretary": (r"\bcabinet secretary\b", [], False, None),
    "home secretary": (r"\bhome secretary\b", [], True, None),
    "foreign secretary": (r"\bforeign secretary\b", [], False, r"\b(?:society|academy|association|club)\b"),
    "rbi governor": (r"\brbi governor\b|\bgovernor of (?:the )?(?:rbi|reserve bank)\b|\breserve bank (?:of india )?governor\b", [], False, r"\bdeputy\b"),
    "sebi chairman": (r"\bsebi (?:chief|chairman|chairperson|head)\b|\b(?:chairman|chairperson|chief) of sebi\b", [], False, None),
    "niti aayog ceo": (r"\bceo\b|\bchief executive\b", [r"\bniti\b"], False, None),
    "niti aayog vice-chairperson": (r"\bvice[- ]chair\w*", [r"\bniti\b"], False, None),
    "isro chairman": (r"\bisro (?:chief|chairman|head)\b|\b(?:chairman|chief|head) of isro\b|\bspace secretary\b", [], False, None),
    "upsc chairman": (r"\bupsc (?:chief|chairman|chairperson|head)\b|\b(?:chairman|chairperson) of (?:the )?upsc\b", [], False, None),
    "bjp national president": (r"\b(?:national )?president\b|\bbjp chief\b|\bparty chief\b", [r"\bbjp\b"], True,
                               r"\b(?:yuva|youth|mahila|morcha|wing|unit|city|vice)\b"),
    "chairman, drdo": (r"\bdrdo (?:chief|chairman|head)\b|\b(?:chairman|chief|head) of (?:the )?drdo\b|\bdefen[cs]e r&d secretary\b", [], False, None),
    "defence secretary": (r"\bdefen[cs]e secretary\b", [], False, None),
    "chief economic adviser": (r"\bchief economic advis[eo]r\b|\bcea\b", [], False, None),
    "election commissioner (senior)": (r"(?<!chief )\belection commissioners?\b", [], True, None),
    "election commissioner (junior)": (r"(?<!chief )\belection commissioners?\b", [], True, None),
    "central vigilance commissioner (acting)": (r"\bvigilance commissioner\b|\bcvc\b", [], True, None),
    "director, cbi": (r"\bcbi (?:chief|director|head)\b|\bdirector of (?:the )?cbi\b", [], False, None),
    "director general, nia": (r"\bnia (?:chief|dg|director general|head)\b|\b(?:director general|dg|chief) of (?:the )?nia\b", [], False, None),
    "chairman, sbi": (r"\bsbi (?:chairman|chief|head)\b|\b(?:chairman|chief) of (?:the )?(?:sbi|state bank of india)\b|\bstate bank of india chairman\b", [], False, None),
    "president, indian olympic association": (r"\bioa (?:president|chief|head)\b|\bindian olympic association\b", [], False, r"\bvice\b"),
    "president, bcci": (r"\bbcci (?:president|chief|head)\b|\bpresident of (?:the )?bcci\b", [], False, r"\bvice\b"),
    "un secretary-general": (r"\b(?:un|united nations) secretary[- ]general\b|\bun chief\b|\bsecretary[- ]general of the (?:un|united nations)\b|"
                             r"\bnext secretary[- ]general\b|\bstraw poll\b", [], False, None),
}

# Union Cabinet: "<portfolio> minister". Most keywords come from the portfolio's name; these need help.
PORTFOLIO = {
    "home affairs": "home", "external affairs": "external affairs|foreign", "road transport": "road transport|transport|highways",
    "electronics": "electronics|it", "information": "information and broadcasting|information & broadcasting|i&b",
    "law": "law|law and justice", "science": "science and technology|science & technology|science",
    "health": "health", "new": "renewable energy|new and renewable energy", "food processing industries": "food processing",
}
CABINET_WIDE = rx(r"\b(?:cabinet|ministry|council of ministers) (?:reshuffle|expansion|rejig)\b|\breshuffle\b.*\b(?:union|modi|cabinet)\b|"
                  r"\bnew (?:union )?ministers\b|\bportfolios? (?:allocated|reallocated|changed)\b")

# World leaders: "<title>, <country>".
TITLES = {"president": r"(?<!vice )(?<!vice-)\bpresident\b", "prime minister": r"\b(?:prime minister|pm|premier)\b",
          "chancellor": r"\bchancellor\b", "managing director": r"\b(?:managing director|md|chief|head)\b"}
COUNTRIES = {"usa": r"\b(?:(?-i:US|U\.S\.|USA)|america|american|united states)\b", "uk": r"\b(?:(?-i:UK|U\.K\.)|britain|british|united kingdom)\b",
             "japan": r"\bjapan\w*", "bangladesh": r"\bbangladesh\w*", "nepal": r"\bnepal\w*", "germany": r"\bgerman\w*",
             "france": r"\b(?:france|french)\b", "canada": r"\bcanad\w*", "pakistan": r"\bpakistan\w*",
             "sri lanka": r"\b(?:sri lanka\w*|lankan)\b", "imf": r"\b(?-i:IMF)\b"}

STOP = {"of", "the", "and", "&", "in", "for", "a", "an", "india", "indian", "senior", "junior", "acting", "national"}


def spec_for(sec, post):
    """(core, [other patterns], skip state headlines, exclude, check foreign) for a post, or None."""
    p = post.lower().strip()
    if p in SPECS:
        core, extra, local, excl = SPECS[p]
        return rx(core), [rx(e) for e in extra], local, rx(excl) if excl else None, sec != "world"
    if sec == "cabinet":
        kws = []
        for part in re.sub(r"^mos \(ic\)\s*", "", p).split(";"):
            first = re.split(r"\s*(?:&|,| and )\s*", part.strip())[0]
            if first:
                kws.append(PORTFOLIO.get(first, re.escape(first) + "s?"))
        k = "|".join(kws)
        return rx(rf"\b(?:{k}) minister\b|\bminister (?:of|for) (?:{k})\b"), [], True, rx(r"\b(?:deputy|shadow)\b"), True
    if sec == "cms":
        names = [n.strip() for n in re.split(r"[()]", post) if n.strip()]
        names += [n.replace("&", "and") for n in names if "&" in n]
        if "jammu" in p:
            names.append("j&k")
        st = "|".join(re.escape(n) for n in names)
        return (rx(r"(?<!deputy )(?<!dy )\b(?:chief minister|cm)\b|\bpresident'?s rule\b"), [rx(rf"(?:^|\W)(?:{st})(?:\W|$)")],
                False, None, True)
    if sec == "world" and "," in post:
        title, country = (s.strip().lower() for s in post.rsplit(",", 1))
        t = TITLES.get(title, r"\b" + re.escape(title) + r"\b")
        c = COUNTRIES.get(country, r"\b" + re.escape(country) + r"\b")
        return rx(t), [rx(c)], False, rx(r"\b(?:vice|deputy|former|ex)\b"), False
    words = [w for w in re.split(r"[^a-z0-9&]+", p) if w and w not in STOP]
    if not words:
        return None
    return rx(r"\b%s\b" % re.escape(words[0])), [rx(r"\b%s\b" % re.escape(w)) for w in words[1:]], False, None, sec != "world"


HONORIFICS = {"gen", "general", "adm", "admiral", "acm", "air", "chief", "marshal", "justice", "dr", "shri", "smt", "lt", "mr", "ms", "mrs", "prof"}
COMMON = {"singh", "kumar", "sharma", "patel", "reddy", "yadav", "gupta", "rao", "das", "khan", "devi", "prasad", "ram", "lal", "chand", "nath", "raj"}


def holder_rx(name):
    """A pattern that finds the current holder's name in a headline (surname or other distinctive part)."""
    toks = [t.strip(".,") for t in re.sub(r"[()]", " ", name).split()]
    keep = [t for t in toks if len(t) >= 3 and t.lower() not in HONORIFICS and t.lower() not in COMMON]
    keep = keep or [t for t in toks if len(t) >= 3 and t.lower() not in HONORIFICS]
    return rx(r"\b(?:%s)\b" % "|".join(re.escape(t) for t in keep)) if keep else None


def about(head, core, extra, local, excl, foreign):
    if not core.search(head) or not all(e.search(head) for e in extra):
        return False
    if excl and excl.search(head):
        return False
    if local and LOCAL.search(head):
        return False
    if foreign and FOREIGN.search(head) and not INDIA.search(head):
        return False
    return True


def post_flags(people, feed):
    since = people.get("checked", "")
    try:
        start = datetime.fromisoformat(since).replace(tzinfo=IST).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        start = ""
    heads = [h for h in feed.get("items", []) if h.get("t", "") >= start and h.get("head")]
    out, seen = [], set()

    def add(sec, post, name, signal, h):
        k = (sec, post, h.get("url"))
        if k in seen:
            return
        seen.add(k)
        who = f"The site lists {name}." if name else "The site lists the cabinet as of its last check."
        if signal == "leaving":
            who = f"Check whether {name} is leaving or the term has changed." if name else who
        out.append({"kind": "post", "sec": sec, "post": post, "name": name, "signal": signal, "head": h["head"],
                    "src": h.get("src", ""), "url": h.get("url", ""), "t": h["t"],
                    "msg": f"Headline: “{h['head']}” ({h.get('src', '')}, {h['t'][:10]}). {who}"})

    rows = []
    for s in people.get("sections", []):
        for r in s.get("rows", []):
            sp = spec_for(s.get("id", ""), r.get("post", ""))
            if sp:
                rows.append((s.get("id", ""), r.get("post", ""), r.get("name", ""), sp, holder_rx(r.get("name", ""))))
    for h in heads:
        head = h["head"]
        for sec, post, name, (core, extra, local, excl, foreign), hold in rows:
            if not about(head, core, extra, local, excl, foreign):
                continue
            named = bool(hold and hold.search(head))
            new_before = re.search(NEXT % core.pattern, head, re.I)
            if not named and (NEW.search(head) or new_before):
                add(sec, post, name, "new", h)
            elif LEAVE.search(head):
                add(sec, post, name, "leaving", h)
        if CABINET_WIDE.search(head) and not LOCAL.search(head) and not (FOREIGN.search(head) and not INDIA.search(head)):
            add("cabinet", "*", "", "new", h)
    out.sort(key=lambda x: x["t"], reverse=True)
    return out[:MAX_POST_FLAGS]

# ---------- dates, order and required fields ----------

DMY = re.compile(r"(?:(\d{1,2})(?:\s*[–-]\s*(\d{1,2}))?\s+)?([A-Za-z]{3,9})\.?(?:\s+(\d{4}))?")


def parse_d(s):
    """'14 Dec 2026', '3–5 Feb 2027', 'Nov 2027', '20 Jan', 'Jan' -> (month, first day or 0, last day or 0, year or None)."""
    m = DMY.fullmatch(str(s).strip())
    if not m or m.group(3)[:3].lower() not in MON:
        return None
    d1 = int(m.group(1) or 0)
    return MON.index(m.group(3)[:3].lower()) + 1, d1, int(m.group(2) or d1), int(m.group(4)) if m.group(4) else None


def first_last(s):
    p = parse_d(s)
    if not p or not p[3]:
        return None
    mo, d1, d2, y = p
    end = date(y + (mo == 12), mo % 12 + 1, 1) - timedelta(days=1)
    return date(y, mo, d1 or 1), date(y, mo, d2) if d2 else end


def data_flags(people, news, static, today):
    out = []

    def bad(where, msg):
        out.append({"kind": "data", "where": where, "msg": msg})

    for s in people.get("sections", []):
        for r in s.get("rows", []):
            if not r.get("post") or not r.get("name"):
                bad(f"people/{s.get('id')}", f"A row in {s.get('title', s.get('id'))} has no post or no name: {json.dumps(r, ensure_ascii=False)[:120]}")

    prev = None
    for c in people.get("changes", []):
        p = parse_d(c.get("d", ""))
        if not p:
            bad("people/changes", f"Change dated “{c.get('d')}” has no date the checker can read.")
            continue
        if prev and (p[0] < prev[0] or (p[0] == prev[0] and p[1] and prev[1] and p[1] < prev[1])):
            bad("people/changes", f"“{c.get('d')}: {c.get('t', '')[:60]}” is out of order: changes must run oldest first.")
        prev = p

    up, dates = people.get("upcoming", []), []
    last_first = None
    for u in up:
        fl = first_last(u.get("d", ""))
        if not fl:
            bad("people/upcoming", f"Upcoming “{u.get('d')}” needs a date with a year, such as “14 Dec 2026” or “Jan 2027”.")
            continue
        first, last = fl
        if last < today:
            dates.append({"kind": "date", "d": u.get("d"), "t": u.get("t", ""),
                          "msg": f"“{u.get('t', '')}” was due {u.get('d')}. Add what happened and remove the entry from upcoming."})
        if last_first and first < last_first:
            bad("people/upcoming", f"Upcoming “{u.get('d')}” is out of order: upcoming runs soonest first.")
        last_first = first

    seen = set()
    oldest = (today - timedelta(days=NEWS_MAX_DAYS)).isoformat()
    for i in news.get("items", []):
        head = i.get("head", "")
        miss = [k for k in ("date", "cat", "head", "sum", "src", "url") if not i.get(k)]
        if miss:
            bad("news", f"“{head[:70]}” is missing {', '.join(miss)}.")
        d = i.get("date", "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            bad("news", f"“{head[:70]}” has date “{d}”; use YYYY-MM-DD.")
        elif d > today.isoformat():
            bad("news", f"“{head[:70]}” is dated {d}, which is in the future.")
        elif d < oldest:
            bad("news", f"“{head[:70]}” ({d}) is older than {NEWS_MAX_DAYS} days; drop it.")
        if (d, head) in seen:
            bad("news", f"“{head[:70]}” appears twice on {d}.")
        seen.add((d, head))
        if i.get("q"):
            w = i.get("w") or []
            if not i.get("a") or len(w) != 3 or i.get("a") in w or len(set(w)) != 3:
                bad("news", f"The quiz question for “{head[:70]}” needs an answer and 3 different wrong options.")
        if i.get("url") and not re.match(r"https?://", i["url"]):
            bad("news", f"“{head[:70]}” has a source link that is not a web address.")

    for g in news.get("glance", []):
        if not g.get("k") or not g.get("v"):
            bad("news/glance", f"A key number is missing its name or value: {json.dumps(g, ensure_ascii=False)[:100]}")
        m = re.search(r"week ended (\d{1,2} [A-Za-z]{3,9} \d{4})", g.get("d", ""), re.I)
        fl = first_last(m.group(1)) if m else None
        if fl and (today - fl[0]).days > WEEKLY_MAX_DAYS:
            bad("news/glance", f"{g.get('k')} ({g.get('v')}) is for the week ended {m.group(1)}; a newer weekly figure is out.")

    for s in static.get("sections", []):
        n = len(s.get("cols", []))
        for r in s.get("rows", []):
            if len(r) != n:
                bad(f"static/{s.get('id')}", f"A row in {s.get('title')} has {len(r)} cells but the table has {n} columns: {r[0] if r else ''}")
        if s.get("id") == "days":
            for r in s.get("rows", []):
                p = parse_d(r[0]) if r else None
                if not p or not p[1]:
                    bad("static/days", f"Important day “{r[0] if r else ''}” needs a date like “10 Dec”.")
    return dates, out

# ---------- source links ----------

def link_status(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "text/html,application/pdf,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            r.read(256)
        return None
    except urllib.error.HTTPError as e:
        return f"error {e.code}" if e.code in (404, 410) else None
    except urllib.error.URLError as e:
        reason = str(e.reason).lower()
        if "name or service not known" in reason or "getaddrinfo" in reason or "nodename nor servname" in reason:
            return "a site that no longer exists"
        return None
    except Exception:
        return None   # timeouts and blocked robots say nothing about the link itself


def links(news):
    todo = [(i.get("head", ""), i["url"]) for i in news.get("items", []) if re.match(r"https?://", i.get("url") or "")]
    todo += [(f"Key number: {g.get('k')}", g["url"]) for g in news.get("glance", []) if re.match(r"https?://", g.get("url") or "")]
    with ThreadPoolExecutor(max_workers=8) as pool:
        res = list(pool.map(lambda x: link_status(x[1]), todo))
    return [{"kind": "link", "label": label, "url": url, "msg": f"Source link for “{label[:80]}” leads to {why}. Find a working link for the same fact."}
            for (label, url), why in zip(todo, res) if why]

# ---------- main ----------

def load(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except Exception:
        return default


def main():
    check_links = "--links" in sys.argv[1:]
    write = "--no-write" not in sys.argv[1:]   # --no-write: only print, e.g. as the last step of a manual update
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    today = now.astimezone(IST).date()
    people, news = load("people.json", None), load("news.json", None)
    if people is None or news is None:
        print("people.json or news.json did not load; leaving checks.json as it is", file=sys.stderr)
        return 1
    static, feed, old = load("static.json", {"sections": []}), load("feed.json", {"items": []}), load("checks.json", {"items": []})

    dates, data = data_flags(people, news, static, today)
    if check_links:
        link_items = links(news)
    else:   # keep yesterday's link results for links that are still on the site
        urls = {i.get("url") for i in news.get("items", [])} | {g.get("url") for g in news.get("glance", [])}
        link_items = [i for i in old.get("items", []) if i.get("kind") == "link" and i.get("url") in urls]
    items = post_flags(people, feed) + dates + link_items + data

    lines = [f"- {i['kind']}: {i['msg']}" for i in items] or ["- Nothing needs checking."]
    print(f"{len(items)} item(s) need checking" + ("" if check_links else " (links not fetched this run)"))
    print("\n".join(lines))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## Fact check\n\n" + "\n".join(lines) + "\n")

    if not write or items == old.get("items"):
        return 0
    OUT.write_text(json.dumps({"updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "items": items}, ensure_ascii=False, indent=0) + "\n",
                   encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
