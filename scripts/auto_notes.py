"""Write exam notes by themselves, free, with Google's Gemini API.

Runs inside the GitHub Actions job (.github/workflows/update.yml), twice a day.
It takes the newest headlines from data/feed.json, reads each story on the
source's own site, asks Gemini to pick the most exam-relevant ones and write
them up, and adds them to data/news.json marked "auto": true.

Gemini only sees the story text, so this script never trusts it blindly:
  - every note must link to one of the stories it was given (source and link
    are copied from the feed, never taken from the model);
  - every number in a note must appear in that story's text;
  - a quiz answer must appear in the story's text, or the quiz is dropped;
  - dates, categories and lengths are checked, and duplicates skipped.
A note that fails is left out. The Claude update (UPDATE_PROMPT.md) later
checks each auto note against more sources and removes the "auto" mark.

Needs the GEMINI_API_KEY environment variable (a free key from
aistudio.google.com, saved as a GitHub Actions secret). Without it the
script does nothing. Standard library only.

  python scripts/auto_notes.py            # add notes (skips if run < 6 h ago)
  python scripts/auto_notes.py --force    # ignore the 6-hour guard
  python scripts/auto_notes.py --dry-run  # read stories, ask nothing, change nothing
"""
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
IST = timezone(timedelta(hours=5, minutes=30))
AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
API = "https://generativelanguage.googleapis.com/v1beta"

MAX_NEW = 6            # notes added per run at most
MAX_STORIES = 24       # stories sent to the model per run
STORY_CHARS = 3000     # story text sent per story
LOOKBACK_HOURS = 36    # how far back to look in the feed
MIN_GAP_HOURS = 6      # skip if the last run was more recent than this
NEWS_MAX_DAYS = 60     # same rule as check_facts.py
CATS = ["Polity", "Economy", "World", "Defence", "Science", "Environment",
        "Health", "Sports", "Awards", "Appointments", "Reports", "Schemes", "Days"]
SKIP_CATS = {"Exam prep"}       # feed categories that are not news events
SKIP_HOSTS = ("news.google.com",)  # links that are redirects, not stories

PROMPT = """You write short current-affairs notes for Indian competitive exams (UPSC, SSC, banking, state PSC).

Below are news stories, each with an id, its date and its full text. Pick at most {n} that matter most for these exams: government schemes and decisions, laws and bills, court rulings, RBI and economic data, reports and indices, appointments to national posts, defence, science and space, international relations, awards, major sports results, important days. Skip crime, accidents, party politics, opinion pieces, celebrity news, and anything already in this list of existing notes:
{existing}

For each story you pick, write one note using ONLY facts stated in that story's text. Never add a number, name or date that is not in the text. Write in your own words; never copy sentences.

Return a JSON array. Each element:
{{
 "id": the story id you used,
 "date": "YYYY-MM-DD", the date the event happened, as the text gives it (else the story date),
 "cat": one of {cats},
 "head": a plain headline, at most 90 characters,
 "sum": 2 or 3 sentences, at most 450 characters,
 "facts": 2 or 3 short exam points, each at most 140 characters, each stated in the text,
 "q": a multiple-choice question whose answer is stated in the text (or "" if none fits),
 "a": the correct answer, at most 60 characters, worded exactly as it appears in the text,
 "w": 3 plausible wrong answers of the same kind, none of them correct
}}
Return [] if nothing is worth a note.

Stories:
{stories}
"""


def now_ist():
    return datetime.now(IST)


def fetch(url, data=None, headers=None, timeout=30):
    h = {"User-Agent": AGENT, "Accept-Language": "en-IN,en;q=0.9"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def clean(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"\s+", " ", s).strip()


def story_text(url):
    """The story's body text, or "" if it cannot be read."""
    try:
        page = fetch(url, timeout=20)
    except Exception:
        return ""
    # 1. Most news sites put the whole story in JSON-LD as articleBody.
    bodies = []
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        for raw in re.findall(r'"articleBody"\s*:\s*"((?:[^"\\]|\\.)*)"', block):
            try:
                bodies.append(clean(json.loads('"' + raw + '"')))
            except ValueError:
                pass
    best = max(bodies, key=len, default="")
    if len(best) >= 300:
        return best
    # 2. Otherwise the paragraphs inside the story's container.
    page = re.sub(r"<(script|style|noscript|svg|nav|header|footer|aside|form)\b.*?</\1>", " ", page, flags=re.S | re.I)
    for marker in ("entry-content", "<article", "articlebody", "story-content", "content-area"):
        i = page.lower().find(marker.lower())
        if i >= 0:
            part = page[i:i + 60000]
            paras = [clean(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", part, re.S | re.I)]
            text = " ".join(p for p in paras if len(p) > 40)
            if len(text) < 300:
                text = clean(part)[:STORY_CHARS * 2]
            if len(text) >= 300:
                return text
    # 3. Any long paragraphs on the page (RBI press releases).
    paras = [clean(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", page, re.S | re.I)]
    text = " ".join(p for p in paras if len(p) > 60 and "copyright" not in p.lower())
    return text if len(text) >= 300 else ""


def words(s):
    return set(re.findall(r"[a-z0-9]{4,}", s.lower()))


def similar(a, b):
    wa, wb = words(a), words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.6


def candidates(feed, news, now):
    have_urls = {i.get("url") for i in news["items"]}
    have_heads = [i.get("head", "") for i in news["items"]]
    since = now - timedelta(hours=LOOKBACK_HOURS)
    out = []
    for it in feed.get("items", []):
        try:
            t = datetime.fromisoformat(it["t"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        url = it.get("url", "")
        if t < since or it.get("cat") in SKIP_CATS or not url.startswith("http"):
            continue
        if any(h in url for h in SKIP_HOSTS) or url in have_urls:
            continue
        if any(similar(it["head"], h) for h in have_heads) or any(similar(it["head"], o["head"]) for o in out):
            continue
        out.append({"head": it["head"], "src": it["src"], "url": url,
                    "day": t.astimezone(IST).date().isoformat(), "cat": it.get("cat")})
    return out[:MAX_STORIES * 2]


def read_stories(cands):
    with ThreadPoolExecutor(max_workers=8) as ex:
        texts = list(ex.map(lambda c: story_text(c["url"]), cands))
    stories = []
    for c, text in zip(cands, texts):
        if text:
            c = dict(c, text=text[:STORY_CHARS * 2])
            stories.append(c)
        if len(stories) >= MAX_STORIES:
            break
    return stories


# ---------- Gemini ----------

def gemini_models(key):
    """Text models that can write, newest Flash first; the free tier covers Flash."""
    try:
        data = json.loads(fetch(f"{API}/models?pageSize=1000", headers={"x-goog-api-key": key}))
    except Exception as e:
        print(f"Could not list Gemini models: {e}", file=sys.stderr)
        return ["gemini-flash-latest", "gemini-2.5-flash"]
    names = []
    for m in data.get("models", []):
        name = m.get("name", "").split("/")[-1]
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        if not name.startswith("gemini") or "flash" not in name:
            continue
        if re.search(r"image|tts|audio|live|embed|thinking|omni|robotics|computer", name):
            continue
        names.append(name)

    def rank(n):
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        version = float(v.group(1)) if v else (99 if "latest" in n else 0)
        lite = "lite" in n
        preview = bool(re.search(r"preview|exp", n))
        return (not lite, not preview, version)

    names.sort(key=rank, reverse=True)
    return names or ["gemini-flash-latest"]


def ask_gemini(key, prompt):
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }).encode()
    last = None
    for model in gemini_models(key)[:4]:
        try:
            raw = fetch(f"{API}/models/{model}:generateContent", data=body, timeout=120,
                        headers={"x-goog-api-key": key, "Content-Type": "application/json"})
        except urllib.error.HTTPError as e:
            last = f"{model}: HTTP {e.code} {e.read()[:200]!r}"
            print(last, file=sys.stderr)
            if e.code in (400, 401, 403):
                break      # a bad key: other models will fail the same way
            continue       # 404 (gone) or 429/5xx (busy or over the free limit): try the next model
        except Exception as e:
            last = f"{model}: {e}"
            print(last, file=sys.stderr)
            continue
        try:
            parts = json.loads(raw)["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
            notes = json.loads(text)
        except (KeyError, IndexError, ValueError) as e:
            last = f"{model}: unreadable answer ({e})"
            print(last, file=sys.stderr)
            continue
        print(f"Gemini model used: {model}")
        return notes if isinstance(notes, list) else []
    raise RuntimeError(f"Gemini gave no usable answer ({last})")


# ---------- checks on what the model wrote ----------

def norm(s):
    s = html.unescape(s).lower()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("₹", "rs ").replace("₹", "rs ")
    return re.sub(r"\s+", " ", s)


def numbers(s):
    """Numbers as written, without thousands separators: '1,25,000' -> '125000'."""
    return {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}


def grounded(claim, text_norm, text_nums):
    return numbers(norm(claim)) <= text_nums


def tidy(s, limit):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= limit else ""


def accept(note, stories, today, existing_heads):
    """A checked note ready for news.json, or (None, reason)."""
    try:
        st = stories[int(note.get("id"))]
    except (TypeError, ValueError, IndexError):
        return None, "unknown story id"
    text = norm(st["text"])
    nums = numbers(text)
    head = tidy(note.get("head"), 120)
    summ = tidy(note.get("sum"), 600)
    if not head or not summ:
        return None, "headline or summary missing or too long"
    if not grounded(head, text, nums) or not grounded(summ, text, nums):
        return None, "a number in the headline or summary is not in the story"
    if any(similar(head, h) for h in existing_heads):
        return None, "already in the notes"
    facts = [f for f in (tidy(x, 160) for x in (note.get("facts") or [])[:3]) if f and grounded(f, text, nums)]
    if not facts:
        return None, "no fact that the story supports"
    cat = note.get("cat") if note.get("cat") in CATS else None
    if not cat:
        return None, f"unknown category {note.get('cat')!r}"
    d = str(note.get("date") or "")
    lo = (today - timedelta(days=3)).isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) or not (lo <= d <= today.isoformat()):
        d = st["day"]
    item = {"date": d, "cat": cat, "head": head, "sum": summ, "facts": facts,
            "src": st["src"], "url": st["url"]}
    q, a = tidy(note.get("q"), 220), tidy(note.get("a"), 80)
    w = [tidy(x, 80) for x in (note.get("w") or [])]
    w = [x for x in w if x]
    if (q and a and len(w) == 3 and len(set(map(str.lower, w))) == 3 and a.lower() not in map(str.lower, w)
            and norm(a) in text and grounded(q, text, nums)):
        item.update(q=q, a=a, w=w)
    item["auto"] = True
    return item, ""


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = set(sys.argv[1:])
    dry, force = "--dry-run" in args, "--force" in args
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key and not dry:
        print("GEMINI_API_KEY is not set; no automatic notes.")
        return 0

    news_path = DATA / "news.json"
    news = json.loads(news_path.read_text(encoding="utf-8"))
    feed = json.loads((DATA / "feed.json").read_text(encoding="utf-8"))
    now = now_ist()
    today = now.date()

    last = news.get("auto_run")
    if last and not force and not dry:
        try:
            if now - datetime.fromisoformat(last) < timedelta(hours=MIN_GAP_HOURS):
                print(f"Automatic notes already ran at {last}; skipping.")
                return 0
        except ValueError:
            pass

    stories = read_stories(candidates(feed, news, now))
    print(f"{len(stories)} new stories could be read.")
    if dry:
        for n, s in enumerate(stories):
            print(f"  [{n}] {s['src']}: {s['head'][:90]} ({len(s['text'])} chars)")
        return 0

    added, skipped = [], []
    if stories:
        existing = "\n".join(f"- {i['head']}" for i in news["items"][:40]) or "(none)"
        block = "\n\n".join(f"[id {n}] {s['day']} | {s['src']} | {s['head']}\n{s['text'][:STORY_CHARS]}"
                            for n, s in enumerate(stories))
        prompt = PROMPT.format(n=MAX_NEW, existing=existing, cats=", ".join(CATS), stories=block)
        try:
            notes = ask_gemini(key, prompt)
        except RuntimeError as e:
            print(e, file=sys.stderr)
            return 0       # never fail the publishing job over this
        heads = [i["head"] for i in news["items"]]
        used = set()
        for note in notes[:MAX_NEW * 2]:
            item, why = accept(note, stories, today, heads)
            if item and item["url"] not in used and len(added) < MAX_NEW:
                added.append(item)
                used.add(item["url"])
                heads.append(item["head"])
            elif not item:
                skipped.append(f"{str(note.get('head', ''))[:70]} ({why})")

    oldest = (today - timedelta(days=NEWS_MAX_DAYS)).isoformat()
    items = added + news["items"]
    items = [i for i in items if i.get("date", "") >= oldest]
    items.sort(key=lambda i: i.get("date", ""), reverse=True)   # stable: new notes first within a day
    news["items"] = items
    news["auto_run"] = now.replace(microsecond=0).isoformat()
    if added:
        news["updated"] = today.isoformat()

    out = {"updated": news["updated"], "items": news["items"]}
    for k, v in news.items():
        if k not in out:
            out[k] = v
    news_path.write_text(json.dumps(out, indent=0, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

    print(f"Added {len(added)} automatic notes.")
    for i in added:
        print(f"  + {i['date']} {i['cat']}: {i['head']} ({i['src']})")
    for s in skipped:
        print(f"  - left out: {s}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Automatic exam notes\nAdded {len(added)}.\n")
            f.writelines(f"- {i['head']} ({i['src']})\n" for i in added)
            f.writelines(f"- Left out: {s}\n" for s in skipped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
