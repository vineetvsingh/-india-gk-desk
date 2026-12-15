# Daily update prompt

Paste this into Claude Code from this folder (or run `claude -p "$(cat UPDATE_PROMPT.md)"`):

---

Update the India GK Desk for today (IST). Check what is already on the site before adding anything new.

0. Run `git pull` first: every hour GitHub adds new headlines to `data/feed.json` and re-runs the automatic fact check into `data/checks.json`. Never edit either file by hand. The recent headlines are a good list of leads for step 3.

1. **Work through the automatic fact check.** Read `data/checks.json`. For each item:
   - `post`: a headline suggests a post has a new holder, or that the holder's term changed. Web-search to confirm. If it is true, update the row and `changes` as in step 5. If it is a false alarm, leave the row alone.
   - `date`: an `upcoming` date has passed. Find out what happened, add a news item or a `changes` line if it matters for exams, and remove the entry from `upcoming`.
   - `link`: a source link is broken. Find a working source for the same fact and replace the URL.
   - `data`: fix what it describes (order, missing field, unreadable date, story older than 60 days, a stale weekly figure).

   When every `post` item is settled, set `checked` in `data/people.json` to today: that clears the post flags on the page.

1b. **Check the automatic notes.** Twice a day GitHub adds notes to `data/news.json` that Google's Gemini wrote from one story each; they have `"auto": true` and show "Written automatically, not yet checked" on the page. For each one, web-search the facts, the date, and the quiz answer and wrong options. Fix anything wrong, delete the note if it is not worth an exam note or cannot be confirmed, and remove `"auto": true` from every note you keep. Count these in the report. Do not add stories that an auto note already covers.

2. **Re-check part of the site against sources**, so every fact is looked at again at least once a week. Use web searches and prefer official sources (PIB, ministry sites, RBI, MoSPI, PRS, News On AIR):
   - every figure in `glance` (Key numbers) and every `upcoming` entry dated in the next 14 days;
   - the news items added in the last two days: date, numbers, names, and whether the linked source supports them;
   - one section of `data/people.json`, by today's weekday: Monday `top`, Tuesday `cabinet`, Wednesday `defence`, Thursday `bureau`, Friday `bodies`, Saturday `cms`, Sunday `world`. Check each row's name, `since` and `note`, and the section's `source` line;
   - one table of `data/static.json`, by weekday: Monday `states`, Tuesday `symbols`, Wednesday `articles`, Thursday `schedules`, Friday `amendments`, Saturday `days`, Sunday `nobel`.

   Correct anything wrong, using the source you checked, and keep a list of corrections for the report. Leave out anything you cannot confirm, rather than guessing.

3. Web-search today's and yesterday's Indian news relevant to competitive exams (UPSC, SSC, banking, state PSC): appointments, government schemes, bills/laws, RBI/economy data, reports & indices, defence, science & space, international relations, awards, sports, important days.
4. Pick 5–8 stories not already in `data/news.json`. For each add an item: `date` (event date), `cat`, `head`, `sum` (2–3 sentences, own words), `facts` (2–3 exam points), `src`, `url`, and where possible a quiz question `q`, answer `a`, and 3 plausible wrong options `w`.
5. If any story changes who holds a post in `data/people.json`, update that row (`name`, `since`, `note`, `new: true`) and add a line to `changes` in date order (oldest first). In `upcoming`, remove dates that have passed and add any newly fixed future date (a retirement, a term end, the next MPC meeting), soonest first.
6. Set `updated` in `data/news.json` to today. Drop news items older than 60 days. If a figure in `glance` has a newer official release (repo rate, CPI, GDP, forex reserves and so on), update its value, date note and source.
7. Validate the JSON files (`python -m json.tool data/<file>.json`), then run `python scripts/check_facts.py --links --no-write`. It should list nothing except items you checked and judged to be false alarms. Commit only the data files you changed (`data/news.json`, `data/people.json`, `data/static.json`) as the repository owner, with no co-author or AI attribution lines, and push to `main` so the live site updates. GitHub then re-runs the fact check by itself.
8. Tell me in 3–6 lines what was added, what was corrected (and the source for each correction), and which flags turned out to be false alarms.
