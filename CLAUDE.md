# India GK Desk

Static GK study page for Indian competitive exams: who holds India's top posts + daily exam-relevant news + 2026 changes + quiz. Background: see `CONVERSATION.md` (kept on the owner's PC only, not in the repository).

## Files
- `index.html` — whole app (HTML/CSS/JS, no build). Loads the two JSON files with `fetch`, so it must be served over HTTP.
- `data/people.json` — `{checked, sections:[{id,title,source?,rows:[{post,name,since?,note?,new?}]}], changes:[{d,t}], upcoming?:[{d,t}]}`. Section ids: top, cabinet, defence, bureau, cms, world. `new:true` = changed in 2026. `changes` is oldest first. `upcoming` = fixed future dates (retirements, term ends, next MPC), soonest first; delete an entry once its date has passed.
- `data/news.json` — `{updated, items:[{date:"YYYY-MM-DD",cat,head,sum,facts:[],src,url,q?,a?,w?:[3 wrong options]}]}`. Items with q/a/w become quiz questions and a "Test yourself" line under the story.
- `start.bat` — starts the local server and opens the page (Windows).

## Run locally
Double-click `start.bat`, or:
```
python -m http.server 8000
# open http://localhost:8000
```

## What the page does
- Daily news: search, category chips, "Test yourself" per story, "Mark revised" (saved in the browser), "Hide revised".
- Who's who: search with highlighting, "New in 2026 only", "Hide names" for self-testing.
- 2026 changes: timeline (newest first by default) plus "Coming up" from `upcoming`.
- Quiz: sets All / People / News / New in 2026 / Missed; rounds of 10, 20 or the whole set; keys 1–4 or A–D; wrong answers go into the Missed set until answered correctly.
- Browser storage keys: `gk-theme`, `gk-read`, `gk-missed`, `gk-best-pct`. A news item is identified by `date|head` and a quiz question by section id + `post`, so renaming those resets that item's saved state.

## Rules for updates
- Verify every appointment and news fact with a web search before adding it; cite the source URL.
- Paraphrase news in your own words; never copy article text.
- Keep `date` as the event date, set `updated` / `checked` to today (IST).
- Validate JSON after editing: `python -m json.tool data/news.json > NUL` (PowerShell: `| Out-Null`).
- Daily routine: see `UPDATE_PROMPT.md`.
