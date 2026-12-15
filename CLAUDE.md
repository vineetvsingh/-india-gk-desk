# India GK Desk

Static GK study page for Indian competitive exams: who holds India's top posts + daily exam-relevant news + 2026 changes + quiz. Background: see `CONVERSATION.md` (kept on the owner's PC only, not in the repository).

## Files
- `index.html` — whole app (HTML/CSS/JS, no build). Loads the two JSON files with `fetch`, so it must be served over HTTP.
- `data/people.json` — `{checked, sections:[{id,title,source?,rows:[{post,name,since?,note?,new?}]}], changes:[{d,t}], upcoming?:[{d,t}]}`. Section ids: top, cabinet, defence, bureau, bodies (agencies, regulators & sport), cms, world. `new:true` = changed in 2026. `changes` is oldest first. `upcoming` = fixed future dates (retirements, term ends, next MPC), soonest first; delete an entry once its date has passed.
- `data/news.json` — `{updated, items:[{date:"YYYY-MM-DD",cat,head,sum,facts:[],src,url,q?,a?,w?:[3 wrong options],auto?:true}], auto_run?}`. `auto:true` = written by `auto_notes.py` and not yet checked (the page labels it). Items with q/a/w become quiz questions and a "Test yourself" line under the story. Optional `glance:[{k,v,d,src,url}]` = the "Key numbers" card (repo rate, CPI, GDP, forex reserves…); keep each value current.
- `data/static.json` — Static GK tables that rarely change: `{sections:[{id,title,intro?,cols:[],rows:[[...]],quiz?:{q,a}}]}`. `quiz.q` is a template where `{0}`, `{1}`… are row cells and `quiz.a` is the answer column; wrong options come from the same column. Section `days` (`"10 Dec"` style dates) also feeds the "Days coming up" card.
- `start.bat` — starts the local server and opens the page (Windows).
- `data/feed.json` — `{updated: ISO time (UTC), items:[{t,cat,head,src,url}]}`. Live headlines, written only by `scripts/update_feed.py`. Never edit it by hand.
- `scripts/update_feed.py` — pulls headlines from public feeds (News On AIR, RBI, The Hindu, The Indian Express, Google News limited to Indian publishers), keeps the exam-relevant ones for 10 days. Standard library only, no API key. Feed list and topic keywords are at the top of the file.
- `data/checks.json` — `{updated, items:[{kind,msg,…}]}`. The automatic fact check, written only by `scripts/check_facts.py`. Never edit it by hand. Kinds: `post` (a headline since `checked` suggests a new holder or a term change; has `sec`, `post`, `name`, `signal` new/leaving, `head`, `src`, `url`, `t`; `post:"*"` = whole cabinet), `date` (an `upcoming` date has passed; `d`, `t`), `link` (source link answers 404/410; `label`, `url`), `data` (a rule below is broken; `where`).
- `scripts/check_facts.py` — the fact checker. Matches recent headlines against each post (patterns in `SPECS`; cabinet, CM and world rows are matched by rule), checks dates, order and required fields, and with `--links` fetches every source link. `--no-write` only prints. Standard library only. When a new kind of post is added to `people.json`, add a pattern to `SPECS` if its usual headline wording differs from its name.
- `scripts/auto_notes.py` — writes exam notes by itself with Google's free Gemini API (key in the `GEMINI_API_KEY` Actions secret; without it, it does nothing). Reads the newest feed stories on their own sites, asks Gemini for at most 6 notes, and keeps a note only if its link is one of those stories and every number in it appears in the story text (a quiz needs its answer in the text too). Adds them with `"auto": true` and records the run time in `news.json` `auto_run` (skips if under 6 hours ago). `--dry-run` lists the stories it would send; `--force` ignores the 6-hour guard. Never invents a source: `src` and `url` come from the feed.
- `.github/workflows/update.yml` — every hour on GitHub Actions runs `update_feed.py` then `check_facts.py` (links on every push and by any run in the 01:00 UTC hour), in the 01:00 and 13:00 UTC hours (or "Run workflow" with "Write automatic exam notes now" ticked) runs `auto_notes.py` before the check, commits `data/feed.json`, `data/news.json` and `data/checks.json` when they changed, and publishes the site to GitHub Pages. Also runs on every push to `main`. Started by GitHub's own schedule (:23 past) and, because that one can be late or skipped, by a free cron-job.org timer (:53 past) that calls the workflow_dispatch API with the owner's fine-grained key (this repository only, Actions read and write). The key lives only at cron-job.org; when it expires the timer's runs fail with 401 and the owner makes a new one.

## How the site stays fresh
- Live headlines: automatic and free, hourly, via GitHub Actions (started by GitHub's schedule and by the cron-job.org timer). Needs no computer and no Claude subscription.
- Fact check: automatic and free, hourly, in the same job. It only flags (on the page and in `data/checks.json`); it never changes the data. A post flag clears when `checked` moves past the headline's date, a date flag when the entry leaves `upcoming`.
- Exam notes (`data/news.json`): twice a day `auto_notes.py` adds Gemini-written notes marked `auto` (free, unattended, checked only against the story they come from). The Claude update then verifies them and removes the mark.
- Who's who (`data/people.json`) and verified notes: only change when the Claude update in `UPDATE_PROMPT.md` is run. That update starts by settling every item in `data/checks.json`, then re-checks a rotating part of the site (one people section and one Static GK table a day, plus key numbers, near dates and the newest stories), so everything is re-verified weekly. The page header shows how old each one is.
- Repository: https://github.com/vineetvsingh/india-gk-desk (branch `main`), site https://vineetvsingh.github.io/india-gk-desk/ (renamed from -india-gk-desk on 14 Dec 2026; the cron-job.org timer URL must use the current name). Commits are authored as Vineet Vikram Singh <smashvineer@gmail.com>, with no co-author or AI attribution lines.

## Run locally
Double-click `start.bat`, or:
```
python -m http.server 8000
# open http://localhost:8000
```

## What the page does
- Daily news has two views. Live headlines: automatic, links out to the source. Exam notes: search, category chips, "Test yourself" per story, "Mark revised" (saved in the browser), "Hide revised".
- Who's who: search with highlighting, "New in 2026 only", "Hide names" for self-testing. A row (or the cabinet heading) flagged by the fact check gets a "May have changed" label linking to the headline.
- News page side panel: Key numbers (`glance`), May be out of date (`post` and `date` items from `data/checks.json` that still apply), Days coming up (Static GK `days`), Coming up (`upcoming`).
- Static GK: searchable tables (every word must match), one chip per section.
- 2026 changes: timeline (newest first by default) plus "Coming up" from `upcoming`.
- Quiz: sets All / People / News / Static GK / New in 2026 / Missed; rounds of 10, 20 or the whole set; keys 1–4 or A–D; wrong answers go into the Missed set until answered correctly.
- Browser storage keys: `gk-theme`, `gk-newsmode`, `gk-read`, `gk-missed`, `gk-best-pct`. A news item is identified by `date|head` and a quiz question by section id + `post`, so renaming those resets that item's saved state.

## Rules for updates
- Verify every appointment and news fact with a web search before adding it; cite the source URL.
- Paraphrase news in your own words; never copy article text.
- Keep `date` as the event date, set `updated` / `checked` to today (IST).
- Validate JSON after editing: `python -m json.tool data/news.json > NUL` (PowerShell: `| Out-Null`), then `python scripts/check_facts.py --no-write` to see anything still flagged.
- Daily routine: see `UPDATE_PROMPT.md`.
